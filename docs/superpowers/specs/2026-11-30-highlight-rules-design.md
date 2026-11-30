# Highlight rules — editable, colored row flags (design)

Date: 2026-11-30 · Branch: `feat/v2-sync`

## Intent

Today the two orange flags ("RFIs impacting work in field", "INC 3 field — requires CCD") are
hard-coded in `backend/userInput/flags.json`; changing one needs a developer and a restart. The
team keeps the real definitions as saved filters in ACC and wants the app to mirror them — and
to add new ones — without a developer. So: a shared set of **highlight rules** that anyone on
the project can create, edit, reorder, recolor, switch off and delete from inside the app.

A rule is "an ACC filter plus a color": when an RFI matches, its row is colored.

## Goals

- Anyone signed in can manage rules; everyone sees the same set (like Increments today).
- Rules can express everything an ACC RFI filter can, plus date and text conditions (below).
- Each rule has a color; matching rows show it in the table and in the Excel export.
- A live "Preview: N RFIs match" while editing, so a rule can be checked against ACC before
  saving.
- The two existing rules carry over unchanged (including today's fixes: "Open" = open,
  openRev1, openRev2; "Answered" = answered, answeredManager, answeredRev1, answeredRev2;
  INC 3 CCD rule = Open + Answered only, 7 Impact options without Concrete).

## Non-goals

- Formatting other than color (bold, text color, cell-level highlight, icons).
- Per-user / private rules.
- "Is not" conditions and OR between conditions (ACC filters don't have them either).
- Notifications or emails when an RFI starts matching.

## Anti-goals (failure even if it works)

- A bad or half-finished rule breaks or blanks the table. A rule that can't be evaluated is
  skipped and shown with a warning in the editor; the view always loads.
- Raw IDs in the UI. Options, people, locations and RFI types always show names; a stored
  value whose name is unknown shows neutral text ("Unknown option"), never a UUID.
- Noticeably slower table loads. Rules are compiled once per request, not per row.
- Silent overwrites when two people edit at once.

## Constraints

- v1 stays live; v2 must never stop functioning (graceful degradation).
- Multiple API instances on Azure → rules live in Postgres, not in a file.
- Dates are shown and compared in Pacific Time (the app's convention); "today" = today in PT.
- Option values only exist for options the app has seen (field list, a synced RFI, or an ACC
  export import). A brand-new ACC option no RFI uses yet can't be picked. **Accepted by the
  user.**

## Approaches considered

1. **Server evaluates rules (chosen).** Rules stored in `app_config`; the view builder
   (`backend/views.py`) already resolves flags and tags each row (`row.flags`), so the existing
   `backend/flags.py` grows to the richer rule format. Table, filter chips and export all read
   the same server result. Date conditions are evaluated at request time, so never stale.
   Preview is a small server call.
2. **Browser evaluates rules.** Instant preview, but the table only carries the columns enabled
   for the increment; rules on hidden fields would force every field to every browser (slower
   loads), and the export would need a second copy of the logic. Rejected.
3. **Editor writes `flags.json`.** Breaks with several server instances and is overwritten on
   deploy. Rejected.

The user picked approach 1.

## Design

### Rule model

```json
{
  "version": 7,
  "updatedAt": "2026-11-30T21:10:00Z",
  "updatedBy": "<user id>",
  "rules": [
    {
      "key": "r_4f2a9c",            // stable, generated on create; never shown
      "name": "RFIs impacting work in field",
      "color": "orange",            // one of the palette ids below
      "enabled": true,
      "conditions": [
        {"field": "status", "op": "in", "values": ["open"]},
        {"field": "attr:743dfa2d-…", "op": "in", "values": ["<option id>", "…"]}
      ]
    }
  ]
}
```

- List order = priority (top wins the row color).
- All conditions must match (AND). Within one condition any listed value matches (OR).
- A rule with zero conditions is not allowed (it would color every row).
- Option, person, location and RFI-type values are stored **by id** (stable when labels are
  renamed); the editor resolves names via `/api/lookups`.

### Conditions

| Field group | Fields | Operators |
|---|---|---|
| Status | `status` — choices: Draft, Submitted, Open (in review) [= open, openRev1, openRev2], Open (Answered) [= answered, answeredManager, answeredRev1, answeredRev2], Closed, Void, Rejected | is any of |
| Built-in dropdowns | Priority, Discipline, Category, RFI type (`rfiTypeId`, names from `rfi_types` config), Cost impact, Schedule impact, Locations | is any of · has any value · is empty |
| Custom dropdowns | every custom attribute with options (CCD Status, Increment, Impact To Ongoing Work, AHJ, Trade Partner, CCD Author(s), Impact to Finite, …) | is any of · has any value · is empty |
| Custom free-text | custom attributes without options (CCD #, Vendor's RFI Number, Notes / Action Items, …) | contains · has any value · is empty |
| People | Ball in court (`assignedTo`), Manager, Created by, Reviewers, Co-reviewers, Watchers, Architects | is any of · is empty |
| Dates | Due date, Created on, Updated on, Opened on, Answered on, Closed on, plus custom date attributes | overdue (due date only: past due and status not Closed/Void) · within the next N days · more than N days ago · before [date] · after [date] · is empty |
| Age | Days open (created → closed, or → today if not closed) | more than N days |
| Text | Title, Question, Official response | contains [phrase] (case-insensitive, whole phrase) |

"Ball in court" is ACC's own label for `assignedTo`; the editor uses ACC's labels.

### Colors

Fixed palette of 8: orange, red, amber, green, blue, purple, pink, gray. Each palette entry
defines, in one shared place (frontend `lib/flags.js` + the export): row tint (Tailwind -50
shade, keeps text at full contrast), left bar (-600), chip (-100 bg / -300 border / -900 text),
and Excel fill (ARGB of the tint). Unknown color id → orange.

### Display

- **Table:** a row matching ≥1 enabled rule gets the top rule's tint and left bar (replacing
  today's hard-coded orange in `RFITable.jsx`). The flags column lists every matching rule name
  (as today), each chip in its rule's color.
- **Filter chips** above the table (today's "Flagged only" chips): one per enabled rule, in its
  color, with count — unchanged behaviour.
- **Excel export:** rows filled with the top rule's Excel fill; the existing "Flags" column
  stays.

### Where rules are stored

- `app_config` key `flag_rules` (same table as `increments`), value = the JSON above.
- If no stored value exists, the server serves the rules from `flags.json` converted to the
  new format (version 0) — so nothing changes until someone first saves. The first save writes
  them to the database; `flags.json` then only seeds fresh installs.
- The converter maps today's label-based rules to option ids using current option labels; any
  label it can't map is kept as an "unresolved" value and shown as a warning in the editor.

### API

- `GET /api/flags/rules` → the stored document (or seeded version 0), with names resolved for
  display warnings (e.g. a value whose option no longer exists).
- `PUT /api/flags/rules` body `{version, rules}` → validates and saves; `version` must equal
  the stored version, else **409** with the current document. Saves `updatedAt`, `updatedBy`,
  `version+1`.
- `POST /api/flags/preview` body `{rule, view}` → `{count, sample: [{customIdentifier, title}]}`
  for the RFIs in that view's table (first 10 by the table's order), evaluated exactly like the
  view does. Unsaved rules are previewed without saving.
- The view payload keeps `flagDefs` (now `{key, label, color, active}` per enabled rule, in
  order) and `row.flags` (matching keys, in rule order).
- All endpoints require a signed-in user (`require_user`), like `/api/config/increments`.

Validation (server): known field + operator combination; values are a list of strings;
N is a whole number 0–3650; dates are ISO dates; phrase non-empty; at most 30 rules, 15
conditions per rule, 200 values per condition, name ≤ 80 chars. Invalid input → 422 with a
human-readable message per rule.

### Editor (Config tab)

New section **"Highlight rules"** below the increment configuration in `ConfigTab.jsx`:

```
Highlight rules                                   Last changed by Jane Doe, Nov 30 1:10 PM
┌──────────────────────────────────────────────────────────────────────────────┐
│ ⋮⋮  ● RFIs impacting work in field        [on]   Preview: 2 match   [Edit][⧉][🗑]│
│ ⋮⋮  ● INC 3 field — requires CCD          [on]   Preview: 2 match   [Edit][⧉][🗑]│
└──────────────────────────────────────────────────────────────────────────────┘
[+ New rule]

Edit rule ───────────────────────────────────────────────────────────────────────
Name  [RFIs impacting work in field      ]   Color  ● ● ● ● ● ● ● ●
Conditions (all must match)
  [Status            ▾] is any of   ☑ Open (in review) ☐ Open (Answered) ☐ Closed …   [×]
  [Impact To Ongoing… ▾] [is any of ▾] ☑ Metal Deck ☑ Rebar ☑ Stairs … (8)          [×]
  [+ Add condition]
Preview in [INC 3 ▾]: 2 RFIs match — 05882 Stud Layout Around…, 05863 Monorail on L3…
                                                             [Cancel]  [Save rule]
```

- Drag to reorder (same drag pattern as the field list). Duplicate (⧉) copies a rule.
- Delete asks for confirmation.
- Value pickers are searchable checkbox lists of names; people pickers search names.
- Preview refreshes (debounced) as conditions change; preview view defaults to the increment
  currently selected in the filters.
- Saving a rule saves the whole list with the version check; on 409 the editor says
  "Someone else changed the highlight rules. Reload to see their changes." and offers Reload
  (the user's unsaved edit stays on screen until they reload).
- Warnings per rule: unresolved values ("1 value no longer exists in ACC"), missing attribute.

### Evaluation

- `flags.compile(rules, lookups, now_pt)` → list of compiled rules, built once per view request
  (where `_context()` builds `flags` today). Each condition becomes a small predicate over the
  stored raw RFI `data`.
- Disabled rules are skipped. A rule that fails to compile is skipped and reported (logged and
  returned as an editor warning) — never an exception out of the view.
- The existing admin-only warning "Orange flags need option labels — import an ACC RFI export"
  is replaced by per-rule warnings in the editor.

## Decided by the user

- Shared set, everyone sees it, anyone on the project can edit.
- Full condition set (status, dropdowns, people, dates, age, text) — no shortcut.
- Formatting = color only.
- Server evaluates rules (approach 1).
- New-option gap accepted.
- Flags concern only open RFIs for the INC 3 CCD rule (Open in review + Open Answered).

## My calls (correct me)

- Fixed 8-color palette; top rule in list order wins the row color.
- Version check with 409 on concurrent save; "last changed by" shown.
- Values stored by id; names resolved for display.
- Preview scoped to one increment view with a 10-row sample.
- Limits: 30 rules, 15 conditions, 200 values.
- `flags.json` kept only as the seed for an empty database.

## Left to the builder

- Component split for the editor; exact Tailwind classes and ARGB values for the palette.
- Debounce interval for preview; test layout and fixtures.
- How the converter reports unmapped labels in logs.
