# CA Log platform — overview (multi-project)

Date: 2026-11-30 · Branch: `feat/v2-sync` · Status: direction agreed; pieces designed one at a time

## Why

NYA maintains a CA log on many projects. The app was built for one (UCSF Helen Diller,
"IFC HDH Tower - All Increments" in ACC), and that project's specifics are built into the code.
The user wants a platform where each project is set up as data — no project-specific code, no
shortcuts.

## Who

NYA-internal only; everyone signs in with their NYA Microsoft (Entra) account.
Roles per project: Admins (the user, IT — across all projects), Principals, PMs, Staff.

## Launch goals (in order)

1. UCSF moves from v1 to v2 (v1 stays live until users accept v2).
2. Admins can set up new projects. The next one is due in a few weeks; nothing is known about it
   yet (platform, access).
3. Submittal support — only after 1 and 2.

## What varies per project (all data, none in code)

| Setting | UCSF today (hard-coded → becomes data) |
|---|---|
| Name, connector platform + connection | ACC, `.env` `ACC_PROJECT_ID` |
| People + role on the project | — |
| Field catalog (custom field / option ids → names) | `fieldList.json` `custom_groups` + export import |
| Scope (which RFIs are "ours") | open + assigned to the connected account ("NYA Team"), `store.py` |
| Base filters (with optional review pile) | INC 1–6 (Custom Search retired 2026-12-01), `classify.py`, FiltersPanel, ConfigTab |
| Highlight rules | `flags.json` |
| "Received by NYA" definition | first assignment to the connected account, `activity.py` |
| Starter people | `SEED_PEOPLE`, `lookups.py` |
| Project-specific exports | INC 3 log export (`inc3_log.py`, `inc3LogExport.js`) |

## Facts that constrain every piece

- NYA only ever gets a plain **user** login on the platform, never owner/admin. Field, option and
  people names come from sync discovery, activity logs and export imports; admin APIs are
  unavailable (403).
- Sync records unseen custom field / option ids; they get names from an import or by hand.
  A brand-new option no RFI uses yet can't be picked until one does (accepted).
- v2 never stops working: UCSF switches from hard-coded logic to its configured data only after
  a side-by-side check shows identical results.
- New per-project settings carry the item kind (`rfi` now) so Submittals reuse them later.

## Shared building block: the condition builder

One condition engine, used for scope, base filters, highlight rules and "Received by NYA":
status · any dropdown (built-in or custom: is any of / has any value / is empty) · people · dates
(overdue, within N days, more than N days ago, before/after, empty) · days open · text contains ·
**has tag** (tag word + values + misspellings → clean match includes, misspelling goes to review;
understands lists/ranges like "2/3", "2-4"; skips dates, sheet numbers, "Inc.") · groups with
ALL / ANY. Server-side evaluation. Every editor has a **Try it** panel (counts + examples).

## Pieces (order)

1. **Projects + roles + admin setup page** — project list/switcher, per-project membership and
   roles, per-project connection (ACC only at launch, behind a connector boundary).
2. **Field catalog per project** — discovered by sync, named by import or by hand; replaces
   `fieldList.json` project data.
3. **Condition builder + scope + base filters + received date** — UCSF's INC 1–6 re-expressed as
   data and proven identical to today's classifier. **Saved views:** "Custom Search" can be saved
   by users as new named views (user, 2026-11-30): private or shared, creator chooses; anyone on the project can create either; increments are shared views of the same kind.
4. **Highlight rules** — draft design in `2026-11-30-highlight-rules-design.md`, to be reworked
   onto this model.
5. After launch: self-service setup for non-admins, Submittals, other connectors.

## Decisions so far

- By the user: NYA-internal; per-project everything above; plain user access; highlight rules
  shared + editable by anyone on the project, color only; simple setup UI (recommended "has tag"
  option accepted); setup is admin-only and hands-on until after launch; Submittals after
  goals 1–2.
- My calls: ACC-only connector at launch behind a boundary; review pile optional per base
  filter; people pickers list only known people; starting role matrix (Admins set up projects;
  PMs manage their project's people and filters; everyone on a project edits highlight rules,
  accepts/rejects, exports) — to be confirmed in piece 1.
