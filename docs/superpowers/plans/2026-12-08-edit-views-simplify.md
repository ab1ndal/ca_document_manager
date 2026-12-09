# Edit views: simplify the views and their rules (proposal, feedback #19)

Status: proposal, not started; user answers of 2026-12-08 folded in (section 8). Feedback #19
(`docs/feedback/2026-12-08-setup-review.md`): "Edit views panel looks too detailed and maybe
unnecessary (e.g. the INC 3 view's rules)". Scope (user, 2026-12-08): **every view is too
complicated, and so are the rules themselves**, not only their display: the increment views
(INC 1-6, RFI and submittal), the "All" views, any other starter view and hand-made views.

Read: `frontend/src/components/ConfigTab.jsx`, `ViewsConfig.jsx`,
`components/conditions/ConditionEditor.jsx`, `TryItPanel.jsx`, `lib/viewsConfig.js`,
`lib/conditions.js`, `lib/starterViews.js`, `backend/conditions/presets.py`,
`backend/conditions/engine.py` (`compile_base`, `_signature`), `backend/app_conditions.py`
(`_view_json`, `/views/starter`, `/views/increment-rules`), and the stored views of the local
`cadocmgr_dev` (read-only `psql`, `default_transaction_read_only = on`; never the live DB).
Method: impeccable critique, degraded (single context, code + local DB reading; no browser
capture, no detector). Mode: Operate.

Note: another branch is changing a "Review rules" button in `ViewsConfig.jsx`; every frontend
task below waits for it to merge (working rule 2).

## 1. What is there today

### The panel

Entry: main page -> Table columns (side sheet) -> "More view settings", or Project setup ->
"Edit views". A full page: a left list of the views the user may edit (shared ones for
`edit_settings` = Admin, PM, assigned Principal; a Staff member's own shared views via
`edit_rules`; everyone's private views; each row "Shared" / "Only me" + "Has a review pile"),
then per view: **Details** (Name, Who sees it, Saved search in a monospace box with query
syntax), **Filter** (the nested condition editor + Try it), **Base filter** (only shared views
with `edit_settings`: "Include" editor, "Use a review pile" checkbox, "Send to review" editor,
a second Try it), **Columns (N)** (the same editor as the Table columns sheet), save bar.

A view's membership is two stored rules: `base_filter` = `{include, review}` (decides
included / needs review; shared Accept/Reject decisions apply on top, keyed by the evidence
signature of the base rule's tag leaves) and `filter` (a further narrowing, no review half).

### Every view kind and its stored rule

| View kind | Made by | Stored rule today | Size | Local `cadocmgr_dev` |
|---|---|---|---|---|
| RFI increment view, with the Increment field ("INC 1".."INC 6") | `/views/starter` preset `increments`, or `/views/increment-rules` | `filter` empty; `base_filter` = `presets.increment_base_filter(n, <field key>, tag set)` | **73 leaves** (include 9 + 6 x 6 = 45, review 28), 3 levels deep, ~9.3 KB JSON | 6 views, 73 leaves each, labels and tag `inc` as the preset writes |
| RFI increment view, older shape (no Increment field) | starter before the field existed / project without the field | same, `increment_key=None` | include 4 + 2 x values, review 3 + 2 x values (16 + 15 for INC 1-6) | none |
| Submittal increment view (`sub-<rfi view id>`) | submittal enable / starter | `submittal_increment_base_filter(n, tag set)` | include 1 leaf; review 4 leaves, 3 levels | none |
| "All RFIs" / "All submittals" | starter preset `all` / submittal enable | `filter` empty, `base_filter` null | 0 | "All submittals" only |
| Hand-made views (shared or "Only me") | the Edit views page | `filter` = any condition tree; `base_filter` only if someone with `edit_settings` wrote one by hand | anything | none in the local copy |

There are no other shared starter views today (`starterCards`: "One list: All RFIs" and
"Increment views" only). The scope, "Received by NYA" rule and highlight rules use the same
`ConditionEditor` but live on Project setup; they are out of this plan's scope (they benefit
from the custom-view editor changes of section 3.3 for free).

### The INC 3 rule in plain words

> List an RFI in INC 3 when the Increment field, the RFI type or the title names INC 3 (the
> Increment field wins when it is filled; the type, when the field is empty; the title, when
> both are empty). Send it to Needs review when those disagree (title INC 3, field INC 4), or
> when only the question mentions INC 3 and the title and field / type don't settle it.

What the page shows for it: an empty Filter first ("every RFI in scope is shown"), then 45
Include rows and 28 Send-to-review rows, each a field select, "has tag", tag-set select, match
select ("is any of" / "incl. misspellings" / "has no tag"), value chips and a remove button:
roughly 300 live controls for one view, all editable.

## 2. Problems, ranked

1. **The increment rule itself is too complicated** (user). It is stored as a 73-leaf expansion
   of a three-line policy. Nobody can read it, and one changed select silently changes
   placement for every RFI and leaves the view no longer recognised as setup-built
   (`preset_increment` matches the exact JSON only). The size also caps a tag set at 6
   phases (`MAX_LEAVES`).
2. **No plain-language answer anywhere**: the base rule has no summary; Staff, who never see
   the Base filter card, can't learn what INC 3 lists at all.
3. **Two rule concepts with jargon names**: "Filter" vs "Base filter", "Include", "Use a review
   pile", "Send to review", "on top of the project scope".
4. **The empty Filter leads** on every starter view and reads as "this view has no rule".
5. **Custom views get the full nested builder** (groups in groups, All / Any / None) even when
   the rule is three flat conditions.
6. **Columns duplicated** with the Table columns sheet the user came from.
7. **Saved search** is a power setting at the top; **two Try it panels**; list hint "Has a
   review pile" is jargon.

Who uses what (roles from `access.py`; frequency estimated): Name / Who sees it: Admin / PM,
rare. Columns: everyone, weekly, already in the side sheet. Saved search: rare / unknown.
Filter: Staff building their own view, rare. Base rule: Admin once at setup, almost never by
hand.

## 3. Design

### 3.1 Label rules (the rules become simple)

**Words.** "Increment" is UCSF's word. Everything a user reads says **label**; the project's
tag set supplies the word and the values ("INC 3", "Phase 3", "Package B"). "Increment views"
becomes "One view per label" (card: "One view per phase or package, found by a label your
team writes, e.g. PH 2"); "Increment field" becomes "label field" ("the field where your team
picks the label", UCSF's is called "Increment"). Code names may stay; screens, error words,
the guide and the help never say "increment".

**Why today's INC 3 rule walks through INC 1-6.** The rule must say "the title and the
Increment field name *the same* label" (otherwise they conflict -> Needs review). The
condition language has no "same value as" test, so the builder spells it out once per value
of the tag set: "(title INC 1 and field INC 1) or (title INC 2 and field INC 2) or ... INC 6".
The same spelling-out repeats for type vs field, title vs type and the "question-only mention
is settled" check: that is how three lines of policy become 73 conditions. The range never
decides *which* view an RFI is in; it only feeds conflict detection.

**New model: the user picks two things.**

1. **Which label**: e.g. INC 3 (one value of the project's tag set).
2. **Where the label may appear**: ticks for *the label field* (when the project has one),
   *the type*, *the title*. Fixed priority field > type > title: the first ticked place that
   carries any label is the reference.

Built in, never shown as conditions:

- **Listed** when the reference names the label and every other ticked place that carries a
  label shares one with the reference.
- **Needs review** when a ticked place names the label but the places conflict, or when the
  label appears only in the question and the title's clean tag does not agree with the
  reference. Misspelled tags count as mentions (as today).
- **The range is internal**: places are compared directly ("do they share a value?"), not
  value by value.

This one definition reproduces both of today's rules exactly: field + type + title = today's
rule with the Increment field; type + title = today's older rule (checked branch by branch
against `increment_base_filter` in task 1). Other tick combinations (title only, field only,
field + title) follow from the same definition, so no new builders, only agreed examples (task
1 tests). Submittal views use the same model with their places (title is the reference;
description / spec title are mentions only), reproducing `submittal_increment_base_filter`.

**Stored shape** (next to today's `{include, review}`, which stays valid for custom rules):

```json
{"preset": "label", "v": 1, "tagSet": "inc", "value": 3, "where": ["field", "type", "title"]}
```

The label field becomes a setting of the tag set ("Field where your team picks the label",
Project setup -> Tags), filled for existing projects from today's catalog-name lookup
(`named_fields.increment_field`); the field key is stored, so a renamed field keeps working.

**Evaluation.** A native evaluator in `conditions/presets.py` (wired in `engine.compile_base`):
parse the ticked places' tags once (same tag parser and memo), apply the two rules with set
intersection. The evidence signature is built from the same `(field, tag)` findings as today
(`engine._signature` over the ticked places + question; `tags.findings_key` keeps the raw
parsed findings, independent of the range), so shared decisions keep their signatures and
never go stale on the switch. For one release the old expansion runs beside it as a shadow
(a `label_rule_mismatch` WARNING per differing RFI: view id, RFI number, both buckets; no
data change), then the expansion path is deleted.

**The range follows the tag set; no surprise moves.** With direct comparison the range no
longer matters, so widening INC 1-6 to 1-7 moves nothing. The only RFIs that could differ from
today are ones carrying a label outside today's range (title "INC 7", field "INC 7": today's
1-6 walk misses that they agree). Guarantees:

- the golden proof (task 3) runs over UCSF's real RFIs and must show zero differences; any
  out-of-range label found there is listed and settled with the user before shipping;
- the shadow log catches any difference on live data for one release;
- a tag set save (range, word or misspellings changed) previews first: "N RFIs would move in
  M views", listed by number (the snapshot `moves` logic over stored rows, read-only), and
  needs a confirm when N > 0 (Admin / PM; audited with the counts).

**Form** (Admin and PM, `edit_settings`): "Label" (select of the tag set's values, in the
project's word), "Where the label may appear" (the ticks; "label field" greyed with the reason
when the project has none), one fixed help line: "When these places disagree, or the label is
only in the question, the item goes to Needs review." "Edit as custom conditions" (confirm)
converts the view to the expanded raw rule for what the form can't express.

"All RFIs" / "All submittals" stay `base_filter: null` and read "Every RFI NYA took part in."
Side effect: the 6-value cap (`MAX_LEAVES`) goes away for label views.

### 3.2 The page, read first

Per view, top to bottom:

1. **Header**: name (inline rename where allowed), "Shared with the project" / "Only you",
   "..." menu (Rename, Who sees it, existing delete if any).
2. **"What this view lists"**: one sentence, then the actions.
   - Label view: "RFIs labelled INC 3 in Increment (the label field), the type or the title.
     RFIs where these disagree, or that mention INC 3 only in the question, go to Needs
     review." (generic project: "RFIs labelled Package B in the title.") + "Change" (the form
     of 3.1, Admin / PM).
   - All: "Every RFI NYA took part in."
   - Custom: the plain-words summary (server `filterSummary`, and a new `baseSummary`), "Edit
     conditions".
   - Extra narrowing (today's Filter), when set: "Also only: <summary>". Action "Narrow this
     view" for anyone who may edit the view.
3. **Columns: removed** (user). A line "Columns are set in Table columns" with a link that
   opens the side sheet (from Project setup: opens the project's main page with the sheet).
4. **Advanced** (collapsed; open when it holds text): Saved search.

Words: "Filter" -> "Narrow this view"; "Base filter" -> "The rule"; "Include" -> "List RFIs
when"; "Use a review pile" / "Send to review" -> "Send to Needs review when"; list hint "Has a
review pile" -> dropped, starter views say "Label view" / "All RFIs".

**How views work** (in-app help): a "How views work" link in the Edit views header opens a
short side panel (about 150 words, static): a view = which RFIs NYA took part in (the
project's scope and "Received by NYA" rule decide that, on Project setup) narrowed by the
view's rule; label views find a label (INC 3, Phase 2, Package B) in the places you tick;
conflicts go to Needs review, where Accept / Reject is shared; "Narrow this view" adds extra
conditions; columns live in Table columns. Ends with "Read the full guide", which shows
`docs/guides/views.md` in the same panel (imported with Vite's `?raw`, rendered by a tiny
headings / paragraphs / lists renderer; no new dependency; one source for repo and app).

**Staff** (user): the one-sentence rule, read-only, at the top of the Table columns side sheet
for the open view (everyone sees it; no edit link without the right).

### 3.3 Custom views: a simpler editor

- Summary sentence first; the editor opens behind "Edit conditions".
- **Flat by default**: one "Show RFIs that match [all / any] of:" switch and a flat list of
  rows. A rule that is flat (one group, leaves only; most custom views) never shows groups.
- **Nesting under "Advanced"**: "Add group" hidden behind an "Advanced: groups" toggle; a
  stored nested rule opens with the toggle on (never flattened silently).
- Leaf rows unchanged in meaning; the tag rows lose the tag-set select when the project has
  one tag set.
- Try it stays, one panel, beside the open editor only.

## 4. What must stay possible

- Hand-written base rules (`{include, review}`) for Admin / PM, with Try it, evaluated exactly
  as today.
- Narrowing any view, renaming, visibility (with today's disabled reasons), saved search.
- Versioned saves, stale-save adoption, unsaved-changes confirmations, save bar wording.
- "Use the Increment field" (`/views/increment-rules`): becomes "tick the label field" on
  label views (button words "Also look in <field name>"); same audit, same recheck count (the
  signature changes there, as today, because the rule reads one more place).
- `snapshot_cli`, `conditions_cli`, the rollout gates: they read the compiled rule, so a label
  rule must be accepted anywhere a base filter is read (`compile_base`, `project.py:574`,
  `views.py` 2344 / 3125 / 3420, `presets.preset_increment`, `_has_review`, `_summary`).
- Submittal views keep their own rule and words.

## 5. Migration of stored rules

- **Detection**: a view is setup-built when its `base_filter` equals, as JSON, the builder's
  output for some saved tag set and value n: `increment_base_filter(n, key, ts)` with the
  project's current Increment field key (-> `where: [field, type, title]`) or with `None`
  (-> `[type, title]`), or `submittal_increment_base_filter(n, ts)` for submittal views
  (generalised `preset_increment`). Exact equality only: anything hand-edited, even one
  condition label, stays raw (shown as a custom view with its summary sentence).
- **Label field setting**: the same run stores the tag set's label field key (from
  `named_fields.increment_field`; none found = no field tick offered).
- **Write**: a CLI, `python -m backend.conditions_cli presets adopt --project <id> [--confirm]
  [--by <upn>]`, under the settings lock (as `/views/increment-rules`): dry run lists each view
  -> preset or "stays custom (edited by hand)"; `--confirm` writes all in one `update_views`
  (versioned, audited `view_updated` + one `view_rules_to_presets`). No SQL migration (the
  column is JSON; nothing to expand), so working rule 1 is untouched.
- **Starter and rebuild routes** write presets from the release on.
- **Rollback**: `presets expand --project <id> --confirm` writes the expansion back (byte-
  identical to today's stored JSON, so older code reads it). Run it before deploying an older
  build.
- **Old code safety**: an older build seeing a preset would fail to compile it. So the release
  that can read presets ships first; adoption is run after it is live (two steps, one release
  apart or same release with the CLI run after deploy).

## 6. Tasks

Each task one commit on a green fast suite; Postgres variants of touched test files only;
frontend `npm test` / `npm run lint` in `frontend/`. Backend tasks own `app_conditions.py` /
`conditions/*` one at a time; frontend tasks wait for the "Review rules" branch.

1. **Label rule: shape, evaluator, matcher.** `conditions/presets.py`: `LabelRule` (validated
   shape; `where` any non-empty subset of field / type / title; value is a value of the tag
   set), `evaluate_label(rule, data, ctx)` -> include / review / None + the signature leaves,
   `expand_label(rule, ctx)` (today's builders, kept for the shadow and `presets expand`),
   `match_label(base_filter, tag_sets, field_key, kind)` -> rule or None. Tests
   (`tests/test_conditions_presets.py`): for every n of INC 1-6, field / no field, submittal,
   on a dense synthetic RFI matrix (every combination of title / type / field / question
   labels incl. misspellings and none) `evaluate_label == compile(expand_label)` for bucket
   and signature; agreed examples for the new tick sets (title only, field only, field +
   title: written with the user's sign-off from the guide's worked examples); `match` round
   trip; a one-condition edit never matches; invalid rules refused (400 code).
2. **Wire it everywhere + shadow.** `engine.compile_base` accepts the label rule; every
   reader of `base_filter` (section 4 list) goes through it; shadow comparison for one
   release (`label_rule_mismatch` WARNING). Tests: `_has_review`, summary, a grep test that
   nothing reads `base_filter["include"]` directly; shadow logs only on a difference.
3. **Golden equivalence over real views** (the user's gate). `tests/test_view_presets_golden.py`:
   real-size stored RFIs (working rule 8; from the local UCSF copy, anonymised as the existing
   golden fixtures) + the six stored INC views and a submittal view; per RFI
   `(bucket, signature, decision state)` with the raw rule == with the label rule; the test
   also lists every label outside the tag set's range found in the data (must be empty or
   settled). Operator proof on the local DB copy: `snapshot_cli take` -> `presets adopt
   --confirm` -> `take` -> `compare` (exit 0) and `moves` (none); stale decision count
   unchanged. `tests/test_rfi_golden.py` / `tests/test_rfi_golden_with_submittals.py` stay
   byte-identical, unedited.

   **Proof (local copy), 2026-12-08** (`cadocmgr_dev`, never the live database). Golden test:
   6,615 anonymised RFIs (`scripts/make_view_presets_fixture.py`; 0 RFIs refused for changed
   label findings, 0 leaks), 6 stored INC views (all matched the field + type + title preset)
   and 6 built submittal views: 0 differences in (bucket, signature, decision state), 0
   `label_rule_mismatch` lines. Labels outside the `inc` set's range 1-6, read with a 1-999
   range: INC 8 in the field (56 RFIs), the type (26) and titles (35), questions (8), plus
   7 and 9-56 from wide ranges / sheet-like numbers in titles and questions; settled: no view
   lists them and every INC view agrees RFI by RFI; INC 8 is a tag set setting for 3b (pinned
   in the test). Operator run: `presets adopt` dry run = 6 views due ("All submittals" has no
   rule); `--confirm` = 6 written, one transaction; `snapshot_cli compare` before / after:
   identical (exit 0); `moves`: none (exit 0). With NYA now per INC 1-6 (included / review):
   0/0, 2/0, 56/0, 3/1, 22/0, 1/0, before and after; 3 decisions (INC 5), 0 stale before and
   after. Rolled back with `presets expand --confirm` (6 written): compare with the before
   snapshot identical (exit 0).
3b. **Tag set save preview.** Tags settings save (range / word / misspellings) returns a dry
   run "N RFIs would move in M views" and needs `confirm` when N > 0. Files:
   `backend/app_conditions.py` (tag set route), `conditions/project.py`; frontend Tags section.
   Tests: route test (no move -> saves directly; a move -> 409 `moves_pending` with the list,
   confirm saves, audited with counts).
4. **Adopt / expand CLI.** `backend/conditions_cli.py` `presets adopt|expand`. Tests:
   `tests/test_conditions_cli.py` (dry run writes nothing; confirm is one versioned
   transaction; hand-edited view untouched; expand restores the exact JSON; sync running ->
   exit 1).
5. **Routes write presets.** `/views/starter` and `/views/increment-rules` store presets;
   `_view_json` adds `rulePreset` (the preset or null) and `baseSummary`. Tests: existing
   starter / increment-rules route tests updated to the preset body; audits unchanged.
6. **Frontend: sentence + preset form.** `lib/viewsConfig.js` `ruleSentence(view, ui)`, preset
   form helpers; `ViewsConfig.jsx` "What this view lists" card, the form (Admin / PM), "Edit
   as custom conditions" confirm. Tests: `lib/__tests__/viewsConfig.test.js` sentences (INC 3
   with / without field, submittal, All, custom, filter only); render test: INC 3 shows the
   sentence and no combobox until "Change"; the form saves a preset body.
7. **Frontend: page cleanup.** Remove the Columns card (link to Table columns; `onOpenColumns`
   from `MainPage.jsx` / `ConfigTab.jsx`, setup entry -> main page with the sheet), Saved
   search under Advanced, word changes, drop "Has a review pile". Tests: render tests for both
   entry points; string assertions.
8. **Frontend: Staff sentence in Table columns.** `ColumnsPanel.jsx` header shows
   `ruleSentence` for the open view. Tests: `ColumnsPanel` render test with a Staff listing.
9. **Frontend: flat custom editor.** `ConditionEditor.jsx` flat mode (root switch + rows),
   "Advanced: groups" toggle, on automatically for nested stored rules; single tag set hides
   its select. Tests: `conditions.render.test.jsx` (flat rule shows no group control; nested
   rule opens advanced; round trip keeps JSON unchanged).
10. **General words.** Every user-facing "increment" -> label wording: `lib/starterViews.js`
    (card title / text, errors such as `increment_field_missing` -> "No label field found"),
    `lib/viewsConfig.js`, setup Tags section, the 6-value cap message. Tests: string
    assertions updated; a test that no rendered Edit views / starter text contains
    "Increment" except a project's own field or tag name.
11. **User guide** `docs/guides/views.md` (short, plain, no ids): what a view is; scope vs
    "Received by NYA" vs a view's rule vs tags (labels); the three groups and Needs review /
    shared Accept-Reject; how to make "one view per phase / package"; how to make a custom
    view (narrowing, conditions, Try it); worked examples: UCSF's INC 1-6 (label field
    Increment + type + title) and a generic project (labels "Package A-D" in titles only);
    what to do when an RFI is in the wrong view. Review: user reads it before task 6 ships.
12. **In-app help.** "How views work" link + side panel in `ViewsConfig.jsx` (new
    `components/views/HowViewsWork.jsx`, words in `lib/viewsHelp.js`), "Read the full guide"
    renders `docs/guides/views.md?raw`. Tests: render test (opens, closes with Esc, focus
    returns), the guide import resolves at build (`npm run build`).
13. **Rollout + docs.** Deploy (shadow on), then `presets adopt` per project (dry run first,
    user OK for the live DB, `ENV_FILE=.env.production PG_ALLOW_REMOTE=1`), snapshot before /
    after as task 3; after one quiet release remove the shadow. CLAUDE.md (Increments, views,
    CLI list), runbook note, feedback #19 status. Review tier: feature (Codex + Claude review
    at release); `backend/VERSION` minor bump.

## 7. Risks

- **A reader missed in task 2** compiles a preset as invalid -> a view empties. Mitigation: one
  `compile_base` entry point; grep test that no module reads `base_filter["include"]` directly.
- **Out-of-range labels**: direct comparison agrees on labels today's 1-6 walk can't see
  (e.g. "INC 7" in both title and field). Mitigation: task 3 lists them on UCSF data (must be
  none or settled), the shadow log for one release, the tag set save preview (task 3b).
  Signatures don't depend on the range (`findings_key` keeps the raw parsed findings).
- **New tick combinations** have no history to compare against. Mitigation: agreed worked
  examples (guide + task 1 tests) before the form offers them.
- **Label field renamed / gone**: the field key is stored on the tag set; a key that no longer
  resolves shows "Label field not found" on the view and the form (as today's
  `increment_field_missing`), never silently drops the tick.
- **Old build reads a preset** (rollback without `presets expand`): views fail to compile.
  Mitigation: section 5 order; the runbook names `expand` as rollback step 1.
- **Cache keys**: the views table is a view input, so adoption moves `view_generation` once
  and rebuilds every group (incremental rebuild re-evaluates all: context change). One-off.
- **Golden fixture realism**: a small fixture can pass while real data differs; task 3's
  local-DB snapshot proof is the gate, not only the unit fixture.

## 8. User answers (2026-12-08)

1. Admins **and** PMs can edit the rule (`edit_settings`, unchanged).
2. Staff see the read-only one-sentence rule at the top of the Table columns side sheet.
3. Drop the Columns card from Edit views; link to Table columns instead.
4. The increment rule itself must become simple: stored as a preset, edited as a small form;
   the raw builder only for custom views; identical placement (golden over the stored UCSF
   views), unchanged signatures / decisions, setup-built rules migrate, hand-edited stay raw.
5. Scope: every view kind.
6. (Q-A) General words, not "increment"; the user picks only the label and where it may
   appear; conflict logic built in; the range is internal and follows the tag set (Q-B folded
   in: no surprise moves, see 3.1); a user guide and in-app help.

## 9. Open questions

(Q-A and Q-B answered, section 8.)

- **Q-C**: the priority between ticked places is fixed (label field, then type, then title):
  when they disagree, the first ticked place that carries a label is the one the others must
  agree with. Is that order right for every project, or should a project be able to change
  it? (Fixed keeps UCSF identical and the form small.)
- **Q-D**: a label in the question only: today it goes to Needs review unless the title and
  the reference already agree on a label. Keep that built in for every project, or make it a
  tick ("Also flag mentions in the question")?
