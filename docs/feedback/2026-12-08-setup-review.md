# User review: project setup (started 2026-12-08)

The user's comments while walking through a new project, as given, with answers to the questions
and the planned wave for each. New comments are appended with the next number. Waves are the
order of work, not a promise of dates; each wave becomes a plan in `docs/superpowers/plans/`
before any build (CLAUDE.md working rule 7).

Status legend: `open` · `answered` (question, no build needed beyond wording) · `planned (wave N)`
· `built, in <version> (pending deploy)` · `done (PR #)` · `live (<version>, PR #)`. Statuses checked 2026-12-09 (2.5.0 live); tick each off after checking it in the app.

## Comments

| # | Comment (short) | Kind | Wave | Status |
|---|---|---|---|---|
| 1 | "New project" asks for a Project ID: what is it? Not ACC; projects not on ACC? Add hints | wording + question | 1 | live (2.1.4) |
| 2 | Admins can delete a project, with confirmation and a long press on Delete | feature | 3 | live (2.2.0, PR #36) |
| 3 | Two near-duplicate "App to allow in ACC" messages; only for ACC projects; pick the source (dropdown) on the first screen and show only that source's setup steps | wording + feature | 1 (duplicate) / 2 (source picker) | live (2.3.0, PR #38) |
| 4 | Setup steps always visible in a side rail (not scrolled away) | UI | 2 | live (2.3.0, PR #38) |
| 5 | Submittals are first-class like RFIs, not an optional add-on | feature | 2 | live (2.3.0, PR #38) |
| 6 | Either document type can be turned off; both on at the start | feature | 2 | live (2.3.0, PR #38) |
| 7 | Later: a library of standard log formats to pick from, with a preview of each | feature | 4 | planned (later) |
| 8 | "Add increment views" is UCSF wording: "Add project views" | wording | 1 | live (2.4.0, PR #43) |
| 9 | Scope vs "Received by NYA": is the second just the definition? How are specific NYA people assigned? | question + wording | 1 (wording) / 4 (people) | answered |
| 10 | Tags "may or may not apply to a new project": what are they, how do they differ from views? | question + wording | 1 | answered; guide + "How views work" live (2.4.0, PR #43) |
| 11 | Like the RFI export used for field mapping, prompt users for an ACC submittal export too so submittal fields get mapped | feature | 2 | live (2.3.0, PR #38) |
| 12 | NYA review time is contractual for RFIs and Submittals both: setup asks for each value | feature | 2 | live (2.3.0, PR #38) |
| 13 | "Sync history" on Project setup gives nothing useful: give it value or remove it | UI | 2 | live (2.3.0, PR #38) |
| 14 | "Fields" split into RFI fields and Submittal fields; it only shows a server timeout | bug + UI | fix now / 2 | live (timeout 2.1.3, PR #33; RFI / Submittal fields 2.3.0, PR #38) |
| 15 | Not sure what "Archived NYA columns" is for | question + wording | 2 | answered |
| 16 | "Back to RFIs" should say "Back to CA Log" | wording | 1b | live (2.1.4, PR #34) |
| 17 | NYA's company or role also times out (nya-parties 8-12 s) | bug | fix now | live (2.1.3, PR #33) |
| 18 | Views: "Review rules" button looks clickable but isn't | bug | 1b | live (2.1.4, PR #34) |
| 19 | "Edit views" panel looks too detailed and maybe unnecessary (e.g. the INC 3 view's rules) | UI | 2 (proposal first) | live (2.4.0, PR #43) |
| 20 | Own custom filters inside a view: define, save, pick between them quickly (different from views) | feature | 4 (plan) | open (plan later) |
| 21 | An attached Excel log = ask what to do: map its columns to (new) app columns with types, preview, then one informed backfill; reorganize UCSF's 12-07 import the same way, never delete | feature | plan now | plan updated (PRs #42, #46), awaiting review; not built |
| 22 | "New" and "Highlights" take too much width in the frozen pane: show them compactly, e.g. small tags under the RFI # / Submittal # | UI | 1c (small) | live (tags 2.2.1, PR #37; "Only new" toggle 2.5.0, PR #47) |

## Answers

**1. Project ID.** It is the app's own short name for the project: the key in our database and in
links (`?project=ucsf-inc3`). It is not an ACC id; it is filled in from the name and can't change
later. The ACC project is chosen in a later step ("ACC project"). Today every project syncs from
ACC; a project with another source (Procore, email/PDF, an Excel log; see memory "RFI sources")
would keep the same kind of ID. Fix (wave 1): label "Link name" (or keep "Project ID" with a hint),
help text "Used in links to this project. Not the ACC project; you pick that later."

**9. Scope vs "Received by NYA".**
- *Scope* = which RFIs belong to this project's log at all (e.g. only the INC 3 RFI types). Every
  view starts from it.
- *Received by NYA* = the rule for "NYA took part" and its date: the first time in an RFI's ACC
  history it matched the rule. Default: NYA's connected ACC account is the assignee or a
  co-reviewer. That date is the "Received by NYA" column, and the mark puts the RFI in the views.
- So yes: the second defines what "received by NYA" means, and the first decides which RFIs are
  even considered. An RFI shows when it is in scope AND NYA received it.
- *Specific NYA people:* in ACC the ball is with NYA's shared account, so ACC doesn't say which
  engineer. The engineer is NYA's own Person column ("Engineer assigned") in the app: team chips,
  the Engr tally, the dashboard's "Open RFIs per engineer", the INC 3 log's Engr. If a project's
  ACC assigns individual NYA people (their own ACC logins), the received rule can name those ACC
  people as well (its "people" conditions). Possible later (wave 4): suggest the Person column
  value from the ACC assignee when it is an NYA person.
- Fix (wave 1): one sentence on each section saying how they combine.

**10. Tags vs views.** A *tag set* teaches the app to read a label in titles and fields, e.g. the
word "INC" + numbers 1-6 + misspellings ("INC3", "Increment 3", "INC 2-4"). It is only a building
block: a view's rule can say "title has tag INC 3". A *view* is a saved list (rules + columns) that
people open. A project that has no such labels in its RFIs needs no tag set; its views just don't
use "has tag" rules. Fix (wave 1): say that on the Tags section, with an example, and hide or
collapse Tags until a view needs one.

**11. Submittal export for mapping.** Today "Import ACC export" (Project setup -> Fields) learns
custom field and option names from an ACC **RFI** log export only; the Submittals field list
exists but nothing fills it from an export. Wave 2: the same import for an ACC submittal log
export (preview, then apply), and the setup steps prompt for both exports (one per document type
that is on).

**12. NYA review time for both types.** Today only Submittals have a setting ("NYA review time",
business days, default 21, Project setup -> Document types; drives "NYA review due" and the
Submittals log's "Due (+N business days)" / OVERDUE). RFIs have none: the INC 3 log's
"Due (+7 days)" is a fixed 7 calendar days in code (`backend/inc3_log.py` `DUE_OFFSET`). Wave 2:
one "NYA review time" per document type, asked in the setup steps (the contract's numbers), used
by the log exports, "NYA review due" and the dashboard's overdue. Open: calendar or business days
per contract (the UCSF master uses +7 / +14 calendar days; the app's submittal setting is business
days) -> suggest asking the number and the kind of days.

**13. Sync history.** Today: a table of every sync run (one every 10 min in the day, about 85 a day:
Started, Sync, Started by, Result, RFIs changed), shown to PMs and Admins on Project setup. Admins
already have the same runs, with details, in Admin -> Recent syncs. Plan (wave 2, with the setup
page rework): remove the table from Project setup; put one status line where the ACC connection
is: "Up to date: last checked 3 min ago; nightly full check done 01:12 PT", plus, only when there
is something to act on, the problem in words (sync failing since <time>: reason; N RFIs ACC
won't show us; fields without names) with a link for Admins to Admin -> Recent syncs.

**14 / 17. Setup page timeouts.** Root cause (2026-12-08, live logs + local timing): opening Project
setup fires ~18 requests at once; "NYA's company or role" (`settings/nya-parties`) rebuilds its
~365 picker options from all 2,971 stored submittals (~12 MB) on every open (0.9 s local, 8-12 s
live) and slows every request running beside it; Fields (`/fields`, alone 0.1-0.3 s) then passes
its 8 s limit. An empty project loads the same page in < 0.6 s. Fix (branch `fix/setup-page-speed`):
cache the options per data generation, check schema/try for the same pattern, Fields load limit
20 s. The split into "RFI fields" / "Submittal fields" sections goes with wave 2.

**15. Archived NYA columns.** NYA columns (the app's own columns, e.g. "Engineer assigned") are
never deleted, only archived; their values are kept. This section lists them so a PM can restore
one or download its values. Wave 2: say that in its description, and show it only when there is
an archived column.

**Wave 2 answers (2026-12-08):**
1. Review time = **business days only** (Mon-Fri, no holidays), one number per document type, asked
   in setup. UCSF RFIs: **5 business days** (replaces today's "+7 days" calendar; INC 3 log header
   "Due (+5 business days)"); UCSF Submittals: **10 business days** (user, 2026-12-08; today's stored value is 21: set it in
   Project setup -> Document types -> NYA review time).
2. Existing RFI-only projects: Submittals stay off until an Admin turns them on.
3. Steps rail on the **left**.
4. New project whose ACC account can't read submittals: keep Submittals on; say so in words with a
   one-click "Turn off Submittals".
5. Sources: ACC, Procore, Email / PDF, Excel log (last three inactive, "coming later").
6. Submittal export import (#11): the UCSF ACC submittal export (2026-12-08, 776 KB xlsx) is at
   `backups/acc-submittal-export-20261208/ucsf-submittals.xlsx` (git-ignored). Fill **companies and people**, and also check custom-field matching
   (submittal custom fields / options: names that differ from ACC's, unnamed or clashing ones, as the
   RFI import does); waits for a real UCSF ACC
   submittal export (xlsx) under `backups/` (user to provide).
7. Private RFI count stays ops-only (not on the status line).

**19. Edit views (answers 2026-12-08).** Proposal: `docs/superpowers/plans/2026-12-08-edit-views-simplify.md`
(branch `docs/edit-views-proposal`). Admins and PMs edit rules; Staff see a one-sentence rule in
the Table columns sheet; the Columns card leaves Edit views (link to Table columns). The INC 3
rule itself is too complicated (~300 condition rows): setup-built increment views move to a
simple preset rule edited as a small form (increment number + where to look); the raw builder
stays for custom views; placement results must stay identical (golden test). User: **all views**
are too complicated, not just INC 3: every view kind (INC 1-6, All, other starters, custom) gets a
simple form or a flatter editor with a plain sentence first. User (Q-A): use general words, not
"increment" (labels / tags such as Phase 3, Package B, INC 3); the user picks only which label and
where it may appear; the conflict check (why the rule scans INC 1-6: other labels in the title /
field send an RFI to Needs review) is built in, never shown as conditions. Needs a user guide to
defining views (docs + in-app "How views work"). Q-C: fixed priority (label field, type, title)
for every project. Q-D: question-only mentions -> Needs review, built in for all projects. Plan
ready: `docs/superpowers/plans/2026-12-08-edit-views-simplify.md` (branch `docs/edit-views-proposal`).

**20. Saved filters inside a view.** Today the table has ad-hoc filters (Filters panel, header
filters, highlight chips) that are not saved by name. Ask: anyone defines named filters (e.g. "Mine,
overdue", "Waiting on Schuff") within a view, saves them, and switches between them in one click
(chips or a dropdown above the table). Open for the plan: personal or shared per view (or both),
which fields/conditions (the same plain editor as #19), default filter per person.

## Waves

**Wave 1: words only (small; frontend; no review beyond one Codex pass).** #1 Project ID hint,
#3 duplicate ACC message removed (one "App to allow in ACC" note, shown only on the ACC
connection step), #8 "Add project views", #9 and #10 section help text.

**Wave 2: setup flow (feature; spec first).** #3 source picker on the New project dialog. Decided
2026-12-08: a dropdown of sources (ACC, Procore, Email, ...); only ACC can be picked for now, the
others are listed but inactive ("coming later"). The chosen source decides which setup steps show; #4 steps in a
sticky side rail with progress; #5 / #6 RFIs and Submittals both standard, both on for a new
project, each can be turned off per project (what "off" hides: views, sync, exports; data kept); #11 the
ACC export import for submittals too, and a setup step asking for each type's export; #12 an NYA review time per document type, asked
in setup; #13 Sync history table replaced by a status line + problems only.

**Wave 3: delete a project (feature).** #2. Decided 2026-12-08: **soft delete**. "Delete" hides the
project on the portal for everyone (Admins included: gone from the switcher, the overview, the
health checks, the scheduler and the pre-warm); its data stays in the database. A full purge of a
deleted project's data is done by hand (ops runbook), never from the app. The audit log keeps its
rows (append-only). Admin only, audited; confirmation dialog + a long press on Delete (about 2 s,
with a visible fill). Still to settle in the spec: allowed on any project or only an archived one
(suggest: any, the dialog says what stops: syncs, views, links), and whether a deleted project can
be restored (suggest: by hand only, with the purge runbook).

**Wave 4: later.** #7 log-format library with preview (today: Project setup -> Log formats lists
only the INC 3 log and Submittals log). #9 suggesting the engineer from ACC assignees.
