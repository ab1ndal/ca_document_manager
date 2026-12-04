# Piece 3 — Condition builder, scope, base filters, received date, saved views (design)

Date: 2026-12-01 · Branch: `feat/v2-sync` · Parent: `2026-11-30-multi-project-platform-overview.md`
Builds on: piece 1 (projects, roles, `access.py`, `audit_log`), piece 2 (field catalog,
`2026-12-01-field-catalog-design.md`). Used by: piece 4 (`2026-12-01-highlight-rules-design.md`).
Order: 2 → 3 → 4.

> **Update 2026-12-01:** the "Custom Search" view has been retired; the app's views are INC 1–6
> only (`views.py` 404s anything else, the snapshot covers INC 1–6). Read the "Custom Search"
> parts below (`custom-search` view, its proof) as superseded; saved views stay a future option.

## Intent

UCSF rules live in code: scope (`store.is_candidate` + `pg_store` SQL), INC 1–6 with a review
pile (`classify.py`, `views.py`), "Custom Search", and "Received by NYA" (`activity.received_at`).
They become per-project **data** built with one **condition builder**, evaluated on the server.
Custom Search becomes **saved views** (private or shared); INC 1–6 become shared views with a
base filter. UCSF switches only after a side-by-side proof shows identical results.

## Goals

- One condition model + one pure engine for scope, base filters, received date, saved views and
  highlight rules (piece 4); every editor has a **Try it** panel backed by the same engine.
- Saved views: anyone on the project can create; private or shared, creator chooses.
- UCSF: INC 1–6, Custom Search, scope and received date expressed as data and proven identical
  (`snapshot_cli prove`) before `classify.py` and the hard-coded scope/received code are removed.

## Non-goals

- An "is not" leaf operator on plain fields (tags have their own "different tag" / "no tag"
  modes; general negation exists only as a "None of" group, added for the title + Increment
  rule below). Free-form formulas, regexes typed by users, cross-RFI conditions.
- Per-user base filters or per-user review decisions. Notifications on match.
- Submittals (the model carries `kind`, nothing else is built).

## Anti-goals

- A broken condition blanks a view. Invalid conditions can't be saved; a stored one that stops
  compiling (e.g. unknown `v`) is skipped with a view warning, never a 500. Tag sets in use
  can't be deleted.
- Ids in the UI: fields, options, people, types always by name; unknown → neutral text.
- Slower views than today, or a re-fetch from ACC because of a condition edit.
- Any UCSF bucket, decision or received date changing during the move-over.
- Views that exclude each other: membership in one view never removes an RFI from another.

## Catalog contract (piece 2, `2026-12-01-field-catalog-design.md`)

- Leaves store `{"field": <catalog key>}` — built-in key (`status`, `assignedTo`, `rfiTypeId`,
  `title`, `dueDate`, …) or the platform's custom attribute id verbatim (no `attr:` prefix) —
  and option **ids** (piece 2 §Contract for later pieces → Referencing).
- Engine pseudo-fields `daysOpen` and `anyText` are not catalog fields: `conditions/fields.py`
  defines them with fixed names ("Days open", "Any text (title, question, RFI #)"); piece 2
  reserves the keys. `receivedByNyaAt` is a catalog built-in whose value this piece defines.
- The engine reads the catalog only through `Catalog.field(key)` (incl.
  `CatalogField.matches_option`) / `resolve()` / `version`; operators are chosen by
  `value_kind` (`options`, `people`, `date`, `text`, `number`, `location`; `complex`/`unknown`
  are not filterable).
- Pickers show visible fields and named, non-hidden options only. Unnamed or hidden references
  still evaluate; unknown ids evaluate as "no RFI has it"; the editor warns as piece 2 specifies.
- **Option matching** is piece 2's rule (§Contract for later pieces → Option matching), applied
  through `CatalogField.matches_option`: a stored value matches option id X if it equals X
  exactly, or is text equal to X's current catalog name after folding (trim, collapse
  whitespace runs, case-insensitive). Needed for UCSF identity (ACC returns some values as
  label text). Conditions store ids only.
- RFI type names = `rfiTypeId` options; people names from `people`. `catalog.version` feeds the
  scope hash below.

## Condition model (JSON, versioned)

```json
{ "v": 1, "kind": "rfi",
  "root": { "all": [
    { "field": "status", "op": "in", "values": ["open", "openRev1", "openRev2"] },
    { "any": [
      { "field": "743dfa2d-…", "op": "in", "values": ["<option id>"] },
      { "field": "title", "op": "has_tag", "tag": "inc", "values": [3], "match": "clean",
        "label": "Title tag INC 3" } ] } ] } }
```

- Node = group `{"all": [...]}` / `{"any": [...]}` / `{"none": [...]}` or leaf `{field, op,
  ...}`; optional `label` (author's words, used in explanations). `none` = true when no child
  holds (editor: "None of"). Empty `all` = true, empty `any` = false, empty `none` = true; a root with no
  leaves is allowed for views ("all RFIs in scope"), refused for base filters and highlight rules.
- Limits: depth ≤ 4, ≤ 50 leaves, ≤ 200 values per leaf, ≤ 20 tag sets per project. `v` bumps
  only on incompatible change; unknown `v` → compile error. `validate(cond, ctx, *,
  require_leaf=False) -> list[str]` returns plain-language 422 messages ("Due date: 'within
  next days' needs a number of days"); `require_leaf=True` for base filters and highlight rules.

### Operators

| Field type | `op` | Semantics (all dates in PT; "today" = today in PT at request time) |
|---|---|---|
| `status` (options) | `in` | status code in `values`. Editor groups ACC codes as in piece 4 (Open = open, openRev1, openRev2; Answered = answered, answeredManager, answeredRev1, answeredRev2; Closed; Void; …) |
| options / location (`rfiTypeId`, priority, discipline, category, locations, custom dropdowns) | `in` · `has_value` · `is_empty` | `in`: any stored value matches a listed option per piece 2's option-matching rule (id exactly, or current catalog name as folded text). `has_value`: ≥1 non-empty value. `is_empty`: none |
| people (`assignedTo`, manager, createdBy, reviewers, coReviewers, watchers, architects, …) | `in` · `is_empty` | values are `{"person": "<id>"}` or `{"ref": "connection"}` (the project's connected platform account, resolved per request). Matches any id/oxygenId/autodeskId in the stored value |
| date / datetime / `receivedByNyaAt` | `overdue` (due date only) · `within_next_days` N · `within_last_days` N · `more_than_days_ago` N · `before` D · `after` D · `is_empty` | `overdue`: due date < today and status not closed/void. `within_next_days N`: today ≤ date ≤ today+N. `within_last_days N`: today−N ≤ date ≤ today. `more_than_days_ago N`: date < today−N. `before`/`after` exclusive, on the PT calendar day. Missing date → false except `is_empty` |
| `daysOpen` (derived) | `more_than` N · `at_most` N | whole days from created to closed, or to today if not closed |
| text (title, question, official response, custom text, `anyText`) | `contains` | any listed phrase is a case-insensitive substring after `normalize()` (NFKC, unicode dashes → "-", whitespace runs → one space). `anyText` = title + " \n" + question + " \n" + RFI # (exactly today's `matches_query` haystack) |
| text or dropdown | `has_tag` | see below |

### "Has tag"

A **tag set** is project data (`tag_sets`, edited in Setup → Tags), referenced by id from leaves:

```json
{ "id": "inc", "name": "Increment", "word": "INC", "values": {"from": 1, "to": 6},
  "misspellings": ["Increment", "I NC", "LNC", "1NC", "|NC", "INK", "IMC", "ICN", "NC"] }
```

Parsing one text (`tags.find(text, tagset) -> [Finding{raw, values, kind: clean|misspelled}]`,
generalised from `classify.TAG_RE`, same normalisation):

1. A tag starts at the word or a misspelling (case-insensitive), not preceded by a letter, digit,
   `_`, `/`, `\` or `.` (skips "zinc 3", "Lvl2/INC3", URLs, file names "vendor_INC3_revA.pdf").
2. `word.` + space is a company suffix and is skipped ("Acme Inc. 3-inch"). `word.` or `word_`
   directly followed by a value is a **misspelling** ("INC.3", "INC_3").
3. Separator: any of space `# : . -` (zero or more). Then a value list: values joined by `/`,
   `&`, `,`, `and`, each optionally repeating the word or a misspelling ("INC2/INC #3",
   "INC2/NC3"). A dash between values is
   an **inclusive range** for all projects ("2-4" means 2, 3, 4; "4-2" the same; "2-4/6" mixes;
   user rule 2026-12-01). There is no per-tag-set dash setting.
4. A value must be in the set and not followed by another digit ("INC10", "INC 7" → nothing).
5. Dates and sheet numbers are skipped: a list followed by `/dd`–`/dddd` ("INC 3/4/2026") or by
   `.digit` ("NC3.1", "INC.3.1") gives nothing.
6. A finding is `misspelled` if its start or any repeated prefix is a misspelling, else `clean`.

On a dropdown field (e.g. RFI type, a custom "Increment" dropdown) the same parser runs on each
selected option's catalog label; only clean findings count (labels are curated).

`match` modes on a leaf with `values` V:

| `match` | true when | UI wording |
|---|---|---|
| `clean` | a clean finding names a value in V | has tag INC 3 |
| `any` | any finding (clean or misspelled) names a value in V | has tag INC 3, incl. misspellings |
| `other` | the field has findings and none names a value in V | has a different INC tag |
| `none` | the field has no findings | has no INC tag |

Examples (tag set `inc`): "INC2 - WP 17-20" → {2} clean · "INC 3/4" → {3,4} ·
"INC 3 and 4" → {3,4} · "NC3" → {3} misspelled · "INC2/INC.3" → {2,3} misspelled ·
"INC 3, 4th floor" → {3,4} (known false positive, kept for identity) · "INC2-5" → {2,3,4,5} ·
"INC 3/4/2026 minutes" → none · "Refer to sheet S-NC3.1" → none · "INC 7" → none.

A base filter uses `clean` for auto-include and `any` for the review pile, which is how
"clean match includes, misspelling goes to review" is expressed.

## Evaluation engine

Package `backend/conditions/` (pure, no I/O): `model.py` (parse, validate, limits), `tags.py`
(parser above), `fields.py` (value accessors per field ref over stored RFI data, via the catalog),
`engine.py`, `history.py` (received date).

- `compile(cond, ctx) -> Compiled | CompileError`; `ctx` = `ConditionContext(catalog, tag_sets,
  connection_user_id, people_names, now_pt)` (`people_names` is used only by `describe`).
  Compiling turns the tree into nested closures once per request. `validate(cond, ctx, *,
  require_leaf=False)` and `describe(cond, ctx) -> str` take the same `ctx`.
- `Compiled.matches(data) -> bool`; `.explain(data)` (matched leaf labels + tag findings;
  `matchedBy` keeps today's `source` / `source~raw` format with catalog field **names**, so
  `labels.matchedByLabel` keeps working); `.reads` (field keys); `.time_dependent`.
- Tag findings are memoised per request per (field text, tag set) and process-wide in an LRU
  (50k entries) keyed by (tag set hash, text hash) — titles rarely change.
- Cost: today's request loads only in-scope rows (a few hundred); the engine evaluates on those.
  Try-it on a scope evaluates all project rows (~6.5k): budget ≤ 300 ms server time, measured by
  a benchmark test on a 7k-row synthetic set; views keep the current `Server-Timing` log.
- **Incremental vs full:** views are evaluated in full on every request (cheap at this size, and
  time-dependent conditions are never stale). Only **scope** is materialised (next section).

## Where conditions are used

### 1. Project scope (which RFIs are "ours")

- Stored as `projects.scope = {"rfi": <condition>}`. The current legacy value
  `{"kind": "assigned_to_connection", "statuses": [...]}` is read as the equivalent condition
  (`status in OPEN` AND `assignedTo in [{ref: connection}]`), so piece-1 defaults keep working.
- Scope may not be time-dependent and may not use `receivedByNyaAt` (compile error otherwise),
  because it is **materialised**: `rfis` gains `in_scope boolean`, computed in Python inside
  `_upsert` (which already runs `extract_columns` per row) with the compiled scope;
  `became_candidate_at` and `open_candidates`/`candidate_ids` use `in_scope` instead of the
  hard-coded status/assignee SQL.
- `projects.scope_hash` = hash(scope, tag sets, catalog version, connection user id). When it
  differs from the hash the rows were computed with (checked at sync end and on view load), the
  project is re-scoped in one transaction (~6.5k rows, < 1 s). Rows newly in scope by a re-scope
  get `became_candidate_at = first_seen_at` so a settings edit doesn't mark them "new".
- **Sync pushdown:** the connector asks the engine for `search_hint(scope)` — the top-level `all`
  leaves on `status in` and people `in` — and uses them in ACC `search:rfis` for reconcile
  (today `{"status": OPEN, "assignedTo": [user]}`). If the scope has no such leaves, reconcile
  searches open RFIs only, or all RFIs if no status leaf. A superset is always correct: rows are
  still filtered by `in_scope`.

### 2. Base filters (with optional review pile)

A base filter lives on a shared view: `{"include": <cond>, "review": <cond> | null}`.
Bucketing, decision-first as today:

1. `matches` = include OR review. A stored decision for the RFI whose signature equals the
   current one and `matches` → `items` (accepted) / `rejected`; else stale → `review`.
2. No decision: include → `items`; review only → `review`; neither → hidden.

**An RFI can belong to several base filters / views at once and is then listed in all of them**
(user rule, 2026-12-01). Every view is evaluated independently against the same scope rows;
nothing is exclusive or "first match wins", and an Accept/Reject in one view never affects
another (decisions are keyed by view, as today by increment). Today's per-increment
`classify(ev, n)` already works this way; the migration keeps it (an "INC 2/3" RFI shows in both).

**Signature** = hash of (engine version, sorted tag findings of every `has_tag` leaf in the
filter, and the values of every other field the filter reads). Editing title words outside a tag
doesn't stale a decision; changing a tag, the type or the Increment dropdown does (as today).
`review_decisions` gains `view_id` and `signature_v2` (additive); see migration.

### 3. "Received by NYA" definition

Per project, `app_config` key `received:rfi`:

```json
{ "v": 1, "kind": "rfi", "when": "first_true_in_history",
  "condition": { "all": [ { "field": "assignedTo", "op": "in", "values": [{"ref": "connection"}] } ] },
  "fallback": ["openedAt", "createdAt"] }
```

- `history.received_at(activities, compiled)`: earliest `published` of an entry where the
  condition holds **on its snapshot (`rfi`) or on its changed values** (differences' `newValue`
  as a partial record; absent fields → leaf false). People matching keeps `activity._mentions`
  (nested ids; substring on plain text) for identity. Fallback as today (`received_fallback`).
- Allowed: status, options, people leaves (what entries carry); no time-dependent leaves.
- The sync activity crawl computes it ("in scope first" ordering now uses `in_scope`). After a
  definition change, RFIs whose `rfi_derived.received_def_hash` differs are re-read, in scope
  first, within the crawl budget; the old value shows until then (never a blank column).

### 4. Saved views

Model (`views` table, below): name, visibility (`private` | `shared`), owner, `filter` (a
condition, ANDed with scope), optional base filter (shared views only), `query` (the free-text
OR search, today's `searchTerm`), ordered `columns` (today's increment field list), position.
"Custom Search" = shared view with empty filter and no base filter. INC 1–6 = shared views with a
base filter. Accept/Reject exists only on views with a review pile.

Request path: scope rows (SQL `in_scope`) → base filter bucketing → view `filter` → saved
`query` → the user's ad-hoc search box `q` (unchanged `parse_query`/`matches_query`) → columns,
highlights (piece 4), sort.

## Permissions

| Action | Needs |
|---|---|
| See shared views, own private views; use Try it on a view filter | `view` |
| Create/edit/delete own **private** view | `view` |
| Create a **shared** view; edit/delete a shared view you created | `edit_rules` |
| Edit/delete any shared view; add/edit a base filter (review pile); reorder shared views | `edit_settings` |
| Scope, received definition, tag sets | `edit_settings` |
| Accept/Reject | `decide` (unchanged) |

Private views are invisible to everyone else, Admins included in the UI (an Admin can read them
only through the database). Every write to a shared view, scope, received definition or tag set
writes an `audit_log` row (before/after) in the same transaction. Optimistic concurrency:
`version` on each view and on each settings document; 409 returns the current copy.

## Data (additive migrations; nothing dropped until phase F)

Migrations take the next numbers after piece 2's migration 6 (piece 4's follow).

- `views` — `id` (slug; UCSF `inc-1`…`inc-6`, `custom-search`), `project_id`, `item_kind`
  (`'rfi'`, as piece 2's tables; the JSON/API field stays `kind`), `name` (UCSF: "INC 1"…"INC 6",
  "Custom Search" — today's names, so snapshots compare by name),
  `visibility`, `owner_key` (lower-cased email; null if migrated), `filter`, `base_filter` (null),
  `query`, `columns`, `position`, `version`, `created_at/by`, `updated_at/by`. Names unique
  (case-insensitive) among shared views and per owner among private views.
- `review_decisions` + `view_id` (backfilled `inc-N`), `signature_v2`; `increment` nullable.
  `user_visits.view` values move from "INC 3" to the view id.
- `rfis.in_scope boolean NOT NULL DEFAULT false` + index `(project_id) WHERE in_scope`;
  `projects.scope_hash`, `projects.conditions_mode` (`legacy` | `shadow` | `conditions`, default
  `legacy` for existing projects, `conditions` for new ones); `rfi_derived.received_def_hash`.
- `app_config`: `tag_sets:rfi`, `received:rfi`. `config:increments` stays read-only until phase F.

## API (all under `/api/projects/{pid}`, `project_access` checked server-side)

| Route | Access | Body / result |
|---|---|---|
| `GET /views?kind=rfi` | view | `{views: [{id, name, visibility, mine, hasReview, position, version, canEdit}]}` (shared + own private) |
| `POST /views` | view / edit_rules if shared | `{name, visibility, filter, query, columns, baseFilter?, fromViewId?}` → 201 |
| `PUT /views/{id}` | per table above | `{version, …}` → view; 409 + current |
| `DELETE /views/{id}` | per table above | 204; decisions of a deleted view are kept (audit) |
| `PUT /views/order` | edit_settings | `{ids}` (shared only) |
| `GET /views/{id}/rows?q=&fields=` | view | today's view payload (`items/review/rejected/counts/warnings/…`) |
| `POST /views/{id}/decisions`, `/seen` | decide / view | as today, keyed by view id |
| `POST /conditions/try` | view (edit_rules for highlight rules, per piece 4) | `{kind, target: scope\|base\|filter\|received\|highlight, condition \| baseFilter, viewId?}` → `{count, counts?: {items, review}, delta?: {added, removed}, examples: [≤10 {id, customIdentifier, title, why}], errors, durationMs}` |
| `GET /conditions/schema?kind=rfi` | view | fields + operators per type + statuses + tag sets + people (names only) for the editor |
| `GET/PUT /settings/scope`, `/settings/received`, `/settings/tags` | view / edit_settings | `{version, value}`; 409 on version |

- Old by-name `GET /views/{view}` ("INC 3") aliases to the view id until the new frontend ships;
  `/config/increments` POST returns 410 after phase D. Try-it never writes or calls ACC; for
  `received` it reports only how many in-scope RFIs would need an activity re-read.

## UI

Frontend work follows the impeccable + taste skills (project rule).

- **Sidebar** (`FiltersPanel`): the Increment select becomes a **View** picker grouped "Shared"
  (position order) and "My views"; search box unchanged; a plain-words **Filters** summary with
  Edit; **Save** (if editable) and **Save as view…** (name + "Only me / Everyone on the project",
  the latter disabled with a reason without `edit_rules`).
- **ConfigTab → Views tab:** list of views the user may edit; per view name, visibility, columns
  (existing drag-and-drop), filter, saved search text, and — for `edit_settings` — **Base filter**
  with two condition editors: "Include" and "Send to review" (toggle "Use a review pile").
- **Setup page** (piece-1 placeholders): Scope, Received by NYA, Tags (word, value range,
  misspellings list, live parse box: type text → findings).
- **Condition editor** (one component, reused by piece 4): rows "field · operator · value",
  "All of / Any of / None of" groups, Add condition / Add group; searchable pickers by name (named options,
  known people, "the connected account"). Keyboard operable, labelled.
- **Try it panel** beside every editor: count (and items/review split for base filters), "+N /
  −M vs saved", up to 10 examples (RFI #, title, why it matched). Debounced 400 ms, abortable,
  never blocks typing; errors shown inline in plain words.

## UCSF migration (never stop functioning)

Phase C writes UCSF's data with a CLI (`python -m backend.conditions_cli migrate-ucsf --project
ucsf-hdh`; idempotent, refuses if views exist unless `--replace`; `--dry-run` prints the JSON):

- Tag set `inc`: word INC, values 1–6, misspellings Increment, I NC, LNC, 1NC, |NC, INK, IMC,
  ICN, NC; `word.`/`word_` + value misspelled (built-in rule).
- Scope: `status in [open, openRev1, openRev2]` AND `assignedTo in [connection]`.
- Received: the definition shown above.
- Views `inc-1`…`inc-6`, for N (T = RFI type, D = Increment dropdown `ba7a05f1-…`, Ti =
  title, Q = question; `nd(S)` = `any[S has_tag none, S has_tag any N]`, "doesn't disagree"):
  - include = `any[ all[T any N, nd(D), nd(Ti)], all[T none, D any N, Ti clean N, nd(Ti)] ]`
  - review = `any[T any N, D any N, Ti any N, all[Q any N, none[settled]]]`, where
    `settled` = the 12 groups `all[Ti clean m, T any m]`, `all[Ti clean m, D any m]` for m =
    1…6 ("title's clean tag and the Increment field agree on some INC m"). 28 leaves, depth 4.
  - query = saved `searchTerm` with the terms `strip_increment_terms` removes today already
    removed; columns = saved `fields`.
  This is `classify.classify` line for line (by_type, by_agreement, candidate set), including
  the **title + Increment rule** (binding user rule 2026-12-01; the legacy classifier is being
  changed to match, so it is part of the reproduction target): when the title's clean tag and
  the Increment field (the Increment dropdown, or the RFI type naming an increment) agree on
  INC m, the question does not place the RFI in any other increment, not even its review pile;
  question-only evidence is ignored. Title and Increment field still list the RFI in every
  increment they themselves name (multi-increment listing unchanged). This is not view
  exclusivity: each view's own condition checks the RFI's fields; no view reads another view's
  result.
- `custom-search`: empty filter, saved Custom Search `searchTerm` and fields.
- Decisions: `view_id = inc-N`; `signature_v2` = new signature computed now **only** for rows
  whose legacy `signature` equals today's `evidence_signature` (fresh decisions stay fresh, stale
  stay stale). In `conditions` mode a decide writes both signatures until phase F.

**Proof before switching** (`projects.conditions_mode`):

1. `shadow`: legacy serves; on each view request the engine also runs (sampled 1 in 5) and any
   difference in bucket membership or decision freshness is logged and counted on
   `/api/admin/health` per project.
2. `snapshot_cli prove --project ucsf-hdh --axis conditions` (piece 2 defines the format-2
   snapshot, the in-process source overrides and `prove --axis`; this piece adds the
   `--conditions-mode legacy|conditions` override and sections `scope` (`in_scope` vs
   `is_candidate` id set) and `received` (per-row `receivedByNyaAt`)): builds both snapshots
   from one store read (no ACC, read-only) and diffs them: per view (by name) bucket ids, flags,
   counts, plus the new sections. Exit 0 = identical.
3. `conditions_cli received-check --project ucsf-hdh`: read-only, fetches activity logs for all
   in-scope RFIs + 300 random others and compares `activity.received_at` with
   `history.received_at`. Must report 0 differences.
4. Switch to `conditions` when 2 and 3 are clean once and shadow shows 0 differences for 3 days
   (user, 2026-12-01: "it should be ok from get go — we are only doing filters"). Rollback = set mode back to `legacy` (data untouched; both
   signatures kept).

Known identity risks the proof covers: type names now go through the tag parser, not `TYPE_RE`
(a type "INC 3/4 …" would give {3,4}, not {3}); label-text option values now match through
piece 2's option-matching rule. Increment option names come from the catalog on both sides,
because piece 2 switches to `catalog` before this phase C. On failure fix data or parser, never
relax the comparison.

## Tests

- `tags`: every case in `tests/test_classify.py` (positives, typos, joiners, negatives, inclusive
  ranges "INC2-5", "INC 3, 4th floor") through the generic parser with tag set `inc`; plus
  other words, out-of-set values, dropdown-label parsing.
- Engine: table-driven per operator (PT day boundaries, missing values, label-text option values,
  `ref: connection`, empty groups, limits, unknown `v`, compile errors returned not raised).
- Equivalence (no DB): on real-shaped fixtures, legacy `classify` tier == engine bucket for N =
  1–6 with the migrated UCSF data (the updated classifier, incl. title + Increment cases:
  agreement via dropdown, via type, question naming another increment, title/Increment naming
  several increments); decision freshness legacy == `signature_v2`;
  `activity.received_at` == `history.received_at` on recorded activity fixtures.
- Store contract (Postgres + in-memory): `in_scope` at upsert, re-scope on hash change,
  `became_candidate_at` unchanged by re-scope, reconcile uses `search_hint`.
- API: access matrix (others' private view → 404; Staff creates shared but can't edit another's
  or a base filter; unassigned Principal read-only), 409s, audit rows, aliases, Try-it no writes.
- Benchmark: 7k synthetic rows, scope Try-it ≤ 300 ms; 600 in-scope rows ≤ 60 ms engine time.
- Frontend: names only (no ids), keyboard flow, Try-it aborts on edit, Save-as visibility rules.

## Risks

- **Parser drifts from `classify.py`:** the old suite runs on the new parser; shadow + prove
  catch the rest.
- **Materialised scope goes stale** (rename, reconnection): `scope_hash` checked at every sync end
  and view load; re-scoping is cheap.
- **Slow or huge conditions:** limits, compile once per request, Try-it shows time.
- **Member leaves:** their private views are kept (owned by email) and return if re-added.

## Phasing (what can ship first)

A. Engine, tag parser, model, validation, equivalence tests — pure code, ships dark.
B. Data (migrations), `in_scope` materialisation reading the legacy scope as a condition (proves
   scope identity early: `in_scope` vs `is_candidate`), `snapshot_cli prove`, `received-check`,
   shadow mode. UCSF stays `legacy`.
C. UCSF migration CLI + proof runs (needs piece 2 switched to `catalog` for UCSF); views API +
   Try-it + by-name aliases. New projects start in
   `conditions` mode with default scope/received and a Custom Search view (no "Setup incomplete"
   for missing base filters — they're optional).
D. Frontend: View picker, Save as, Views tab, editor + Try-it, Setup sections. Piece 4's editor
   can start here.
E. UCSF switch to `conditions` after the proof criteria.
F. One release later: remove `classify.py` from serving (incl. its `INCREMENT_ATTR` constant),
   legacy scope SQL, `is_candidate`, `config:increments` writes, old `signature`/`increment`
   columns. (`fieldList.json`, incl. its increment options, is removed by piece 2 step 5.)

Piece 4 depends on: phase A (engine) for its evaluation, phase D (editor + Try-it UI) for its
editor; its UCSF proof uses the same `snapshot_cli prove`.

## Contract for piece 4 (highlight rules)

- A rule's condition is a v1 `kind: rfi` condition as above; every operator is allowed — rules may
  be time-dependent and may use `receivedByNyaAt` and `has_tag`.
- `compile(cond, ctx) -> Compiled | CompileError`, `Compiled.matches(data)`, `.explain(data)`,
  `validate(cond, ctx, *, require_leaf=False) -> list[str]`, `describe(cond, ctx) -> str`
  (plain-language summary; unnamed → "Unnamed field"/"Unnamed option", unknown id → "1 value is
  no longer known", per piece 2). `ctx` = `ConditionContext` above.
- Option matching: piece 2's rule (§Contract for later pieces → Option matching), via
  `CatalogField.matches_option`; nothing else.
- Rules are evaluated on the rows a view returns (after scope/base/filter), compiled once per
  request with the same `ctx` as the view. A rule's result depends only on the RFI, never on
  which view lists it; highlights never decide view membership (views are independent; an RFI
  in several views is listed, with the same highlights, in each).
- Try-it: `POST /conditions/try` with `target: "highlight"`, `condition`, optional `viewId`
  (access `edit_rules`), result shape above (≤ 10 examples), evaluated over that view's rows or
  the scope if no view. Piece 4 adds no Try-it route of its own.
- Proof: `snapshot_cli prove --axis highlights` (piece 4 adds the axis and its
  `--highlight-source` override; the `flags` per-row content already exists).
- Editor: the shared condition editor component + Try-it panel; piece 4 adds name and color only.
- Rules with no leaves are refused (`validate(..., require_leaf=True)`).

## Decisions I made (for review)

1. **Tag sets are project data referenced by id**, not inlined per condition. Cost if wrong: a
   data reshape; inline copies would be easy to generate.
2. **"has tag" has four match modes (clean / incl. misspellings / different tag / no tag)**
   instead of a general "is not". Enough to re-express INC 1–6 exactly. Cost: users wanting "is
   not" on other fields wait for a later operator (additive).
3. **Dash ranges are inclusive for all projects** ("2-4" = 2, 3, 4; reconciled per user rule
   2026-12-01; no `dash` setting). Cost if wrong: RFIs with ranges change evidence and return to review.
4. **Scope is materialised (`in_scope`); no time-dependent or received-date leaves in scope.**
   Cost: "updated in the last 90 days" as scope is impossible without a non-materialised path.
5. **Sync uses a superset search hint derived from scope**, falling back to open/all RFIs. Cost:
   slower reconcile (~45 s full listing) for scopes without status/people leaves.
6. **Base filters (review pile + Accept/Reject) only on shared views**, edited with
   `edit_settings`. Cost: users wanting a private review pile can't have one.
7. **Shared views: create with `edit_rules`, edit own; `edit_settings` edits any; private views
   need only `view` and are invisible to everyone else, Admins included.** Cost: policy table
   only; Admin support for private views needs a DB query.
8. **Signature = tag findings + values of other fields read**, with a one-off re-sign of fresh
   UCSF decisions and both signatures kept until phase F. Cost if wrong: decisions shown stale
   (visible, recoverable by re-deciding), never lost.
9. **Received date = first activity entry where the condition holds on its snapshot or
   changed values**, status/options/people leaves only. Cost: a definition based on another
   signal (e.g. a custom date field) needs a second `when` kind (additive).
10. **Proof gates (set by user 2026-12-01): prove + received-check clean once, shadow 0
    differences for 3 days.** Expected to match from day one (filters only). Cost: a rare
    difference could surface after the switch; rollback is setting the mode back.
11. **Small calls:** "within N days" split into next/last; `before`/`after` exclusive on PT
    days; view ids are slugs (UCSF `inc-1`…`inc-6`, `custom-search`); Try-it ≤ 10 examples +
    delta, no writes; limits depth 4 / 50 leaves / 200 values / 20 tag sets / 50 private views.
    Cost: each is a constant or wording change.
12. **Explanations (`reason`) become generic** (matched leaf labels + findings); UCSF's migrated
    leaves carry labels close to today's text, `matchedBy` keeps its format. Reason text is not
    part of the identity proof. Cost: review-panel wording changes slightly for UCSF users.
13. **New projects start in `conditions` mode** with default scope/received and Custom Search;
    base filters optional, so "Setup incomplete" clears once scope is saved and the platform
    project is picked. Cost: low.
14. **Option matching uses piece 2's single rule** (id exact, or current catalog name folded:
    trim, collapse whitespace, case-insensitive), via `CatalogField.matches_option` (reconciled;
    previously an ad-hoc "current label" addition here). Cost: none beyond piece 2's.
15. **`validate`/`describe` take the same `ConditionContext` as `compile`** (they need tag sets
    and people names), with `require_leaf` as a keyword (reconciled). Cost: signature only.
16. **Proof uses piece 2's `snapshot_cli` format 2 + `prove --axis conditions`**, views compared
    by name; this piece adds the `scope`/`received` sections (reconciled). Cost: none.
17. **`views.item_kind` column (API field `kind`); migrations numbered after piece 2's 6;
    `fieldList.json` removal left to piece 2** (reconciled). Cost: naming only.
18. **Title + Increment rule (user rule 2026-12-01) expressed with a new `none` ("None of")
    group** in UCSF's review condition, since "agree on some INC m" can't be negated with tag
    modes alone. Leaves still have no "is not" operator (decision 2 otherwise stands). Cost: one
    more group type in the model, engine and editor; any rule/view may use it.

## Open questions

None. All items above are delegated decisions; the user may overturn any of them.

## Amendment 2026-12-03: a doubt only on a mismatch

User rule: "Only have a doubt when there is a mismatch or an exclusion." Needs review per
increment n only when (a) the title (any INC tag) or the RFI type names INC n and the Increment
field (else, when it is empty, the type) does not, or the field (type) names INC n but shares no
increment with a title / type that names some; or (b) n is named only in the question (unchanged,
including "not placed when a clean title tag agrees with the field"). No explicit exclusion signal
exists; exclusion is a shared Reject (decisions still apply first). Everything else is included:
e.g. title INC 3 + field [INC 3, INC 4] is included in INC 3 and INC 4. `legacy_base_filter(n)`
(include half: 45 leaves, depth 4) and `classify.classify` implement it and are proven equal on the
grids; the previous base filter is frozen as `legacy_base_filter_v1` and stored views on it are
updated by `conditions_cli inc-rule` (dry run by default, audited, idempotent). Signatures are
unchanged (same fields and tag set read), so no decision turns stale or fresh.

