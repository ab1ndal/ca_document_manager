# Piece 4 — Highlight rules, per project (design)

Date: 2026-12-01 · Branch: `feat/v2-sync` · Parent: `2026-11-30-multi-project-platform-overview.md`
Supersedes: `2026-11-30-highlight-rules-design.md` (single-project draft, kept as history).
Builds on: piece 1 (projects, roles, `access.py`, `audit_log`), piece 2 (field catalog),
piece 3 (condition builder).

## Intent

Today two orange flags are hard-coded for UCSF in `backend/userInput/flags.json`, resolved by
attribute/option *label* in `backend/flags.py`, and applied to every project. They become
**highlight rules**: per-project data, shared by everyone on the project, editable in the app
by anyone with `edit_rules`. Each rule has a name, a color and a condition from the shared condition
builder. Everything in the old draft about the condition list, preview and concurrency still
applies unless this spec changes it.

## Goals

- Per project, per item kind (`rfi` now): an ordered list of rules (name, color, condition,
  enabled), evaluated on the server and returned with view rows.
- Rule editor reuses the condition builder UI, including its **Try it** panel.
- Highlights are readable without color, in the table and in the Excel export.
- UCSF's two flags become UCSF rule data, proven identical before `flags.json`/`flags.py` go.

## Non-goals

- Formatting other than color (user decision). Per-user/private rules. Notifications.
- Rules spanning projects or a firm-wide rule library (copying between projects: after launch).
- Its own condition language: whatever piece 3 supports, rules support; nothing extra.

## Anti-goals

- A bad rule breaks or blanks the view. A rule that fails to compile is skipped, logged and
  flagged in the editor; the view always loads.
- Raw ids in the UI or export (rule ids, option/field/person ids). Unknown names → neutral text.
- UCSF highlights changing during the move-over (no extra, missing or reordered matches).
- Project data in code: after phase D no project's rules live in a file.
- Color as the only signal (WCAG 1.4.1).

## Contracts used (pieces 2 and 3)

This spec owns no condition or catalog semantics; it uses, unchanged:

- **Field and option references** — piece 2 `2026-12-01-field-catalog-design.md` §Contract for
  later pieces → Referencing: `{"field": <key>}` where a custom field's key is the bare platform
  attribute id (no `attr:` prefix; the 2026-11-30 draft's `"attr:<uuid>"` is gone) and option
  **ids**, never labels. Stored as-is in the rule.
- **Option matching** — piece 2 §Contract for later pieces → Option matching, via
  `CatalogField.matches_option`: a stored value matches option id X if it equals X exactly, or
  is text equal to X's current catalog name after folding (trim, collapse whitespace runs,
  case-insensitive). This is what today's `flags.py` does (some ACC values come back as label
  text); the UCSF proof in phase C depends on it. Rules store ids only.
- **Unnamed / hidden / unknown references** — piece 2 §Contract for later pieces → Behaviour:
  rules keep evaluating while a name is missing; only display degrades.
- **Condition model and engine** — piece 3 `2026-12-01-condition-builder-design.md` §Condition
  model and §Contract for piece 4: v1 `kind: rfi` conditions, every operator allowed;
  `compile(cond, ctx) -> Compiled | CompileError` once per request with the view's
  `ConditionContext`; `Compiled.matches(data)`; `validate(cond, ctx, require_leaf=True)` for 422
  messages; `describe(cond, ctx)` for summaries. Limits are the builder's.
- **Try it** — piece 3's `POST /conditions/try` with `target: "highlight"` (access
  `edit_rules`); this piece has no Try-it route of its own.
- **Views are independent** — piece 3 §Base filters (binding user rule 2026-12-01): an RFI that
  matches two or more increments / base filters / views is listed in all of them. Highlights
  never change that (see Evaluation).

## Rule model

New table (one row per rule; `app_config` holds single documents and has no per-row history):

```sql
CREATE TABLE highlight_rules (
  project_id text NOT NULL, item_kind text NOT NULL DEFAULT 'rfi', id text NOT NULL,
  name text NOT NULL, color text NOT NULL, condition jsonb NOT NULL,
  position int NOT NULL, enabled boolean NOT NULL DEFAULT true, version int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL, created_by text NOT NULL,
  updated_at timestamptz NOT NULL, updated_by text NOT NULL,
  PRIMARY KEY (project_id, item_kind, id)
);
CREATE UNIQUE INDEX highlight_rules_name ON highlight_rules (project_id, item_kind, lower(name));
```

- `id`: short random text (`hr_4f2a9c`), never shown. Migrated UCSF rules keep their legacy
  keys (`impacting_field`, `inc3_field_ccd`) so the before/after snapshots compare as-is.
- `name`: 1–60 chars, unique per project (the chip text is how people tell rules apart).
- `color`: palette id (below); unknown id renders as `gray`.
- `position`: priority, 0 = highest. `enabled=false` rules are not evaluated.
- A condition with no leaves is rejected (it would highlight every row). Max 30 rules per
  project and item kind.
- `created_by`/`updated_by` store the user key; the API returns display names.
- Projects table gains `highlight_source text NOT NULL DEFAULT 'rules'` (`legacy` | `rules`).
  Only UCSF is set to `legacy`, by the migration (phase A).

### Palette (fixed, 8)

`red, orange, amber, green, teal, blue, purple, gray`, defined once in
`frontend/src/lib/highlightPalette.js` (with a Python copy in `backend/highlights.py` holding
only the ids and Excel ARGB). Per color: **chip** (Tailwind -100 bg, -900 text, -400 border;
text contrast ≥ 7:1), **marker** (shade chosen per color to reach ≥ 3:1 against white, WCAG
1.4.11, e.g. amber uses -700), **Excel fill** (ARGB of the -100). Every color also has a name
("Orange") for the color picker and screen readers. A unit test checks every contrast ratio.

## Evaluation

- `backend/highlights.py` replaces `flags.py`. In `ViewService._context()`: load the project's
  enabled rules (one query), compile each through the engine once per request.
  `row["flags"]` = ids of matching rules in priority order; `flagDefs` = `[{key, label, color,
  active}]` for enabled rules in priority order. **Wire names stay `flags`/`flagDefs`** so
  `snapshot_cli`, `lib/flags.js`, filter chips and export keep working unchanged.
- Multiple matches: the row lists all of them; the **top-priority** one decides the marker
  color and the export cell fill. Priority orders rules **within a row only**: it never makes
  rules exclusive and never affects which views list an RFI. A rule's result depends only on
  the RFI, so an RFI listed in several views (piece 3: views are independent, never
  first-match-wins) shows the same highlights in each. The "Highlighted:" chips narrow only the
  current view's display.
- Compile failure → `active: false` in `flagDefs`, logged, a warning on that rule in the editor;
  no row gets it. The admin-only `WARN_FLAGS_INACTIVE` banner goes away.
- `highlight_source = 'legacy'` → today's `flags.py` path, for that project only. Today
  `flags.json` is applied to every project; after phase A new projects get rules (none until
  someone adds some).
- Dates evaluate in PT at request time (the engine's rule), so "overdue" is never stale.

## Display (reconciles the critique item "drop row tint + legend")

The critique (`docs/ui-ux-review.md`) found row tints barely visible, clashing with AG Grid's
selection highlight and needing a legend. Highlights therefore **do not tint rows**:

- **Table:** the pinned first column gets a 4 px left marker in the top rule's marker color
  (fast scanning), and a **Highlights** column (pinned, after the "New?" column) shows one chip per
  matching rule: color dot + rule name, priority order, wrapping. Chip `title`/`aria-label`:
  "Highlight: <name>". The name is always shown, so color is never the only signal. Status
  tints and both legend entries go away together with the critique fix (status badge column);
  if that fix lands later, only the flag tint and `FLAG_LEGEND` are removed now.
- **Filter chips** above the table (today's "Flagged only" → renamed **"Highlighted:"**): one
  per enabled rule in its chip color, with count; on = filled with the marker color, white text,
  plus `aria-pressed`. Unchanged behaviour otherwise.
- **Excel export:** the existing "Flags" column is renamed **"Highlights"**, holding names joined by ", "
  in priority order; that cell (only) is filled with the top rule's Excel fill. No whole-row
  fill: it would hide the export's own banding and isn't readable when printed in grayscale. The
  text column is.
- Rows with no highlight show nothing (no "None" text).

## Editor UI

- Page `/projects/{id}/highlights`, reached from a **"Manage highlights"** link next to the
  "Highlighted:" chips and from the setup page's "Highlight rules" placeholder (piece 1). Not
  in the setup page itself: setup is admin/PM; rules are editable by Staff too.
- List: drag handle · color dot + name · enabled toggle · plain-language summary of the condition
  (from `describe`) · "Last changed by Jane Doe, Nov 30 1:10 PM" · Edit · Duplicate · Delete
  (confirm). Order changes save on drop.
- Edit (side panel): Name · Color (8 swatches, radio group with color names) · the condition
  builder component (piece 3) · its Try it panel showing count + up to 10 examples for a chosen
  view (default: the view currently open) · Cancel / Save. Save is disabled while validation
  fails; 422 messages show inline.
- 409 (someone else saved this rule): "Jane Doe changed this rule. Reload it to see their
  changes." The user's edit stays on screen until they reload. Reorder 409 reloads the list.
- Users without `edit_rules` (unassigned Principal) see the list and summaries read-only; no
  edit controls are rendered.
- Frontend work uses the `impeccable` and `taste` skills (project rule).

## Permissions

| Action | Admin | Principal (assigned) | PM | Staff | Principal (unassigned) |
|---|---|---|---|---|---|
| See highlights in views/export | ✓ | ✓ | ✓ | ✓ | ✓ |
| List rules (read-only) | ✓ | ✓ | ✓ | ✓ | ✓ |
| Create / edit / reorder / enable / delete, Try it | ✓ | ✓ | ✓ | ✓ | |

Enforced server-side with `project_access("view")` / `project_access("edit_rules")`; no new
action in `access.py`.

## API (all under `/api/projects/{pid}`, `kind` defaults to `rfi`)

| Route | Access | Body → result |
|---|---|---|
| `GET /highlight-rules?kind=rfi` | view | → `{rules: [{id, name, color, enabled, position, version, condition, summary, warnings, createdBy, createdAt, updatedBy, updatedAt}], palette, canEdit}` |
| `POST /highlight-rules` | edit_rules | `{kind, name, color, condition, enabled}` → 201 rule (added at the bottom) |
| `PUT /highlight-rules/{id}` | edit_rules | `{version, name, color, condition, enabled}` → rule; 409 + current rule if version differs |
| `DELETE /highlight-rules/{id}?version=` | edit_rules | → 204; 409 on version mismatch |
| `PUT /highlight-rules/order` | edit_rules | `{kind, ids: [...]}` → list; 409 if the id set differs from stored |

Try it uses piece 3's `POST /conditions/try` with `{kind, target: "highlight", condition,
viewId?}` (access `edit_rules`) → `{count, examples[≤10], errors, durationMs, …}`.

422 for invalid name/color/condition (engine messages), duplicate name, or the 31st rule. Writes
run in one transaction with their audit row.

## Audit

`audit_log` actions: `highlight_rule_created`, `_updated`, `_deleted`, `_reordered`,
`_enabled`, `_disabled`, `highlight_rules_migrated`. `detail` holds `{kind, id, name}` plus the
full rule **before** and **after** (deletions are hard deletes; the audit detail is the record
for recreating a rule). Visible in the existing per-project audit list (`GET .../audit`).

## UCSF migration (never stop functioning)

1. **Phase A deploy:** table + `highlight_source`; UCSF set to `legacy`. Nothing visible
   changes.
2. **Convert:** `python -m backend.highlights_cli import-legacy --project ucsf-hdh [--dry-run]`
   reads `flags.json` and, through UCSF's catalog (piece 2, switched to `catalog`), maps each
   attribute name → field key (the bare platform attribute id) and each label → option id(s),
   matching names with piece 2's folding (`flags.py` also accepts ACC's "NN - " prefix on
   attribute names; the converter does the same). Status lists are written out explicitly (`open` → open, openRev1,
   openRev2; `answered` → answered, answeredManager, answeredRev1, answeredRev2), so no aliases
   remain. Color `orange`, legacy key as id, order as in the file. **Any unmapped
   attribute or label → exit 2, nothing written** (it prints what is missing; fix with an
   export import / catalog naming, then rerun). Idempotent: refuses if the project already has
   rules unless `--replace`.
3. **Shadow:** while `legacy`, the view also evaluates the rules and logs any row whose rule
   ids differ from the legacy flag keys; `/api/admin/health` shows `highlightShadowMismatches`
   per project (`/api/health` is unauthenticated and aggregate-only). Zero is required.
4. **Prove:** `snapshot_cli prove --project ucsf-hdh --axis highlights` (piece 2's format-2
   snapshot and `prove --axis`; this piece adds the `--highlight-source legacy|rules` override,
   in-process only) builds both from one store read and must exit 0 for every view (the
   per-row `flags` content already compares flag keys). Then set `highlight_source=rules`. On
   any later difference: set back to `legacy` (instant rollback, one column), fix, repeat.
5. **Phase D:** after UCSF runs on `rules` through the v2 side-by-side acceptance, delete
   `flags.json`, `flags.py`, the `legacy` path, the shadow check and `WARN_FLAGS_INACTIVE`.
   v1 is untouched throughout (it never read `flags.json`).

## Tests

- Backend: CRUD + version 409s + order 409; name uniqueness (case-insensitive); 30-rule cap;
  access matrix incl. unassigned Principal 403 on writes and 200 on GET; cross-project id
  guessing → 404; audit row per write in the same transaction.
- Evaluation: priority order of `row.flags`; disabled skipped; compile failure → inactive, view
  still 200; rule on an unnamed option still matches; option matched by label text (piece 2 rule: case/whitespace folded); an RFI in
  two views shows the same highlights in both.
- Legacy converter: the real `flags.json` against a fixture catalog → expected conditions;
  unmapped label → exit 2, no rows written; rerun refused without `--replace`.
- Equivalence: for a fixture set of RFIs (incl. label-text values, openRev/answeredRev states,
  Concrete excluded from INC 3 rule) `flags.row_flags` == `highlights` ids, rule by rule.
- Frontend: palette contrast test; chips render names in priority order; marker color = top
  rule; export column text + fill; read-only list without `edit_rules`; no ids in any output.

## Risks

- **Engine semantics drift from legacy** (label-text values, status aliases): caught by the
  equivalence test, shadow mode and snapshot compare before any switch.
- **Piece 3 slips:** phases A and C need only piece 3's engine (its phase A); the editor (phase
  B) waits for piece 3's editor UI (its phase D). UCSF keeps legacy highlights meanwhile.
- **Removing the row tint lowers at-a-glance visibility:** the marker + pinned chip column keep
  a scan cue; revisit after users try it.
- **Many rules slow views:** compile once per request; 30-rule cap; the view timing log shows it.

## Phasing

Order 2 → 3 → 4. Migration numbered after piece 3's.

A. Table, `highlight_source`, `highlights.py` evaluation, API, audit, shadow check (UCSF
   `legacy`). Needs piece 3 phase A (engine). B. Editor page + table/export display change
   (needs piece 3 phase D UI). C. UCSF convert → shadow zero → snapshot proof → switch. Needs
   piece 2 step 4 (UCSF on `catalog`). D. Delete `flags.json`/`flags.py`/legacy path.

## Decisions I made (for review)

1. **No row tint; marker + named chips** instead (resolves the critique). Cost if wrong: put
   a tint back in `getRowStyle`, about one hour.
2. **Own table, one row per rule** (not an `app_config` document). Gives per-rule authorship,
   per-rule 409s and per-rule audit. Cost if wrong: a moderate data move to a document.
3. **Wire names `flags`/`flagDefs` kept**; migrated rules keep legacy keys as ids, so the
   existing snapshot tool proves equivalence unchanged. Cost: slightly odd naming in the API.
4. **Per-rule optimistic concurrency** (version) instead of whole-list versioning. Cost if
   wrong: low; reorder has its own id-set check.
5. **Palette of 8** (red, orange, amber, green, teal, blue, purple, gray), with names, contrast
   tested. Cost: adding colors later is additive.
6. **Top priority wins marker/fill; all matches listed.** Cost: none to change the order.
7. **Editor on its own page**, not the setup page, because Staff can edit rules. Cost: low.
8. **Export: names column + top-color cell fill, no full-row fill.** Cost: small export
   change.
9. **Unique rule names per project; 30-rule cap; 60-char names.** Cost: a 422 users may hit.
10. **Hard delete with full before/after in audit** (no trash/undo). Cost: restoring needs an
    Admin to read the audit entry.
11. **`flags.json` stops applying to non-UCSF projects** at phase A (it is UCSF data). Cost:
    none visible; their flags were inactive anyway.
12. **Converter refuses on any unmapped label** rather than keeping "unresolved" values (the
    old draft). Cost: UCSF switch waits for catalog naming, which piece 2 provides.
13. **Try it requires `edit_rules`** (it is an editor tool), via piece 3's
    `POST /conditions/try` `target: "highlight"`; the own `POST /highlight-rules/try` route is
    dropped (reconciled). Cost: unassigned Principals can't preview, which they don't need.
14. **Renamed in the UI** "Flags"/"Flagged only" → "Highlights"/"Highlighted:". Cost: wording
    only.
15. **Assumed contracts replaced by pieces 2/3's real ones** (reconciled): bare attribute-id
    field keys (no `attr:`), piece 2's option-matching rule, `compile(cond, ctx)` /
    `validate(cond, ctx, require_leaf=True)` / `describe(cond, ctx)`. Cost: none.
16. **Proof via `snapshot_cli prove --axis highlights`** (in-process override, one store read)
    instead of flipping the DB column between two takes; shadow count on `/api/admin/health`
    (reconciled). Cost: none.
17. **Priority is within a row only; highlights never affect view membership** (reconciled
    with the 2026-12-01 independent-views rule). Cost: none.

## Open questions

None. All items above are delegated decisions; the user may overturn any of them.
