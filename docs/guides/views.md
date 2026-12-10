# How views work

A guide for Admins and PMs who set up the views of a project. Label views are set with a small
form, every rule reads as a plain sentence, and custom views use a simple list of conditions.

## What a view is

A view is a saved list of RFIs that people open in the CA log, for example "INC 3" or
"All RFIs". Every view starts from the same pool, the RFIs NYA took part in, and its rule
picks the ones that belong in it. A view can be **shared with the project** (everyone on the
project sees it) or **only you** (a private view).

The columns a view shows are set in **Table columns** on the main page, not on Edit views.

## Four settings, four jobs

| Setting | Where | What it decides |
|---|---|---|
| Scope | Project setup -> Scope | Which RFIs belong to this project's log at all. |
| Received by NYA | Project setup -> Received by NYA | When NYA took part in an RFI, and the date. By default: NYA's connected ACC account is the assignee or a co-reviewer. |
| Labels (tags) | Project setup -> Tags | How to read a label such as "INC 3" or "Phase 2": a word, a number range and common misspellings. |
| A view's rule | Edit views -> the view | Which of the RFIs NYA took part in this view lists. |

Read them as a funnel:

1. **Scope** keeps the RFIs that belong to the project's log.
2. **Received by NYA** keeps the ones NYA took part in. Once NYA has taken part in an RFI it
   stays in the pool, even if NYA is later taken off it in ACC.
3. **The view's rule** picks this view's share of that pool.

Void, draft and private RFIs (ones ACC refuses to show NYA's account) are never listed.

Labels are not a filter on their own. They teach the app to *read* a label; a view's rule then
uses them ("labelled INC 3"). A project whose team writes no labels needs no tag set.

A label is a word followed by a number: "INC 3", "PH 2", "PKG 4". The tag set names the word
("INC"), the range of numbers ("1 to 6") and misspellings to accept ("ICN", "INCR"). Letters
as values ("Package B") are not read today.

## The three groups

Every view splits its RFIs into groups, picked with the switch above the table:

| Group | Lists |
|---|---|
| With NYA now | Open RFIs where NYA is the assignee or a co-reviewer now (the default). An RFI NYA already answered as a co-reviewer moves out until it is reopened. |
| Open, with others | Every other open RFI of the view: open, but not waiting on NYA. |
| Closed | Closed and rejected RFIs. |
| All | The three together. |

The groups follow ACC: an RFI moves between them by itself when its status or assignee
changes. You never set a group by hand.

**Reopened RFIs** get one row per review round, like the Excel log: "4487.1" for the first
round and "4487.1 (reopened)" for the next. Each round has its own received and answered dates
and its own NYA columns; earlier rounds sit under Closed as "Earlier round". Accept / Reject
applies to the RFI, so all its rounds move together.

## Needs review, Accept and Reject

Inside each group a view can hold two lists:

- **Included**: RFIs the rule is sure about.
- **Needs review**: RFIs the rule found but is not sure about (a doubt). Shown above the table
  as "Possible matches".

**Accept** adds a doubtful RFI to the view; **Reject** hides it. The decision is **shared**:
it counts for everyone on the project, and **Undo** returns the RFI to its automatic place.

A decision holds while the label evidence it was made on stays the same. When someone changes
the title, type or label field in ACC, the RFI comes back to Needs review marked **Signals
changed**, so a person looks again. A rejected RFI stays rejected until then.

"All RFIs" has no Needs review: it lists every RFI NYA took part in.

## One view per phase or package (label views)

Most projects want one view per phase, increment or package. Make them on Project setup ->
Edit views -> Add project views -> **One view per label** (one view per value of the tag set:
INC 1 to INC 6 gives six views). Set up the tag set first (Project setup -> Tags).

Each label view has a small form (Admins and PMs):

1. **Label**: the value this view lists, e.g. INC 3.
2. **Where the label may appear**: tick any of
   - **the label field**: the ACC field where your team picks the label (set once per tag
     set: "Field where your team picks the label"; greyed out, with the reason, when the
     project has none),
   - **the type**: the RFI type,
   - **the title**.

That is all. The rest is built in:

- **Priority is fixed**: label field, then type, then title. The first ticked place that
  carries any label is the reference.
- **Listed** when the reference names the label and every other ticked place that carries a
  label shares one with it.
- **Needs review** when a ticked place names the label but the places disagree, or when the
  label is only in the question and the title does not settle it.
- **Misspellings count** (e.g. "INCR 3" for INC 3) as mentions; they can never settle a
  question-only mention on their own.
- An RFI can carry several labels (field "INC 3, INC 4") and is then listed in every view they
  name.
- RFIs that name no label are in no label view. Use "All RFIs" to see them.

The page sums up the rule in one sentence, for example: "RFIs labelled INC 3 in Increment
(the label field), the type or the title. RFIs where these disagree, or that mention INC 3
only in the question, go to Needs review." Staff see the same sentence, read-only, at the top
of Table columns.

Changing the tag set (its word, range or misspellings) first shows how many RFIs would move
between views, by number, and asks you to confirm.

## Custom views

For anything a label can't express ("every RFI from the structural engineer", "open RFIs with
a due date this month"), make a custom view: Edit views -> **New view**.

- **Narrow this view**: extra conditions that any view can have, label views too. The view
  then lists only its RFIs that also match ("Also only: Discipline is Structural").
- **Conditions**: "Show RFIs that match [all / any] of:" and a list of rows, each a field, a
  test and values ("Status is any of Open"). Groups of conditions (a condition inside a
  condition) sit behind **Advanced: groups**; most views never need them.
- **Try it**: runs the conditions you are editing on the project's RFIs before you save, and
  shows which ones would be listed. Use it every time.
- **Who sees it**: "Shared with the project" (Admins and PMs) or "Only you".
- **Edit as custom conditions** turns a label view into a custom one, for the rare rule the
  form can't hold. It can't be turned back into the form.

## Worked example 1: UCSF, INC 1 to INC 6

Tag set: word "INC", values 1 to 6, misspellings as the team writes them. The label field is
the ACC field "Increment". Each of the six views ticks **label field, type and title**.

| Increment field | Type | Title | Question | Where it is listed |
|---|---|---|---|---|
| INC 3 | | INC 3 Footing rebar | | INC 3 |
| INC 3, INC 4 | | INC 3 Slab edge | | INC 3 and INC 4 |
| INC 4, INC 5 | | INC 3 Slab edge | | Needs review in INC 3, INC 4 and INC 5 (title and field disagree) |
| (empty) | INC 2 | INC 2 Pile cap | | INC 2 (the type is the reference) |
| (empty) | (no label) | INCR 3 Stair detail | | INC 3 (title only, misspelled: still listed) |
| INC 3 | | INC 3 Wall opening | "also affects INC 5" | INC 3 only (title and field agree, so the question doesn't count) |
| (empty) | (no label) | Wall opening | "see INC 5 drawings" | Needs review in INC 5 (only the question names it) |
| (empty) | (no label) | Wall opening | | No label view (see All RFIs) |

Ranges in a label count: "INC 2-4" names INC 2, 3 and 4. "INC 3 - 4th floor" names only
INC 3.

## Worked example 2: a project with packages in titles only

The team writes "PKG 1" to "PKG 4" at the start of RFI titles and has no label field. Tag set:
word "PKG", values 1 to 4. Each of the four views ticks **title** only; the sentence reads
"RFIs labelled PKG 2 in the title."

| Title | Question | Where it is listed |
|---|---|---|
| PKG 2 - Curtain wall anchor | | PKG 2 |
| PKGs 2 and 3 - Shared shaft | | PKG 2 and PKG 3 |
| Curtain wall anchor | "same as PKG 3" | Needs review in PKG 3 |
| PKG 2 - Anchor | "also in PKG 3" | PKG 2 only |
| Curtain wall anchor | | No package view (see All RFIs) |

## An RFI is in the wrong view

Work down this list:

1. **Is it in NYA's pool at all?** Look for it under the **All** group of "All RFIs" (or open it with Find RFI).
   If it is in no view, check Scope and Received by NYA on Project setup.
2. **Is it in another group?** An open RFI not with NYA is under "Open, with others"; a closed
   one under "Closed".
3. **Is it in Needs review?** Accept or Reject it there. That settles it for everyone.
4. **Is the label wrong in ACC?** Fix the title, type or label field in ACC. The next sync
   (within about 10 minutes in working hours, or Sync now) moves the RFI. This is the best fix:
   the log and ACC then agree.
5. **Is the label written in a way the app doesn't read?** Add the misspelling to the tag set
   (Project setup -> Tags, with its preview of the moves).
6. **Is the rule wrong for many RFIs?** Change the ticks of the label view, or narrow the view.
   Try it before saving.

Never make a second view to "catch" missing RFIs: fix the label or decide them in Needs review,
so every view keeps one rule people can read.
