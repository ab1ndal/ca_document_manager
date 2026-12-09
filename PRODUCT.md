# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Primary: NYA engineers and project managers doing construction administration (CA).** They work at a desk on a large monitor and open the app several times a day to see what is with NYA right now, read RFIs and submittals, decide which increment an item belongs to, assign engineers, track NYA's own notes, and export the log.
- **Occasional: Principals and Admins.** Principals check workload, overdue items and response numbers across projects. Admins set up projects, connect ACC, manage people and watch sync health.
- Roles: Admin and Principal are firm-wide; PM and Staff are per project. People who left NYA or are inactive keep their history but lose access.

## Product Purpose

CA Document Manager is NYA's construction-administration log for RFIs and submittals, across many projects. It copies each project's items from the owner's platform (Autodesk Construction Cloud today) into its own database on a schedule, sorts them into what is with NYA now, open with others, and closed, and adds NYA's own columns (engineer assigned, status, notes) on top.

Success in a year: the app *is* the CA log. Every NYA CA project's RFI and submittal log lives here, the Excel logs are retired, and responses are tracked and on time.

## Positioning

It replaces the manual step of re-keying platform items into an Excel CA log. Items arrive from the platform already sorted into NYA's increments and "with NYA now", carry NYA's own team columns and decisions shared by the whole team, and export in the exact shape of NYA's existing logs (INC 3 log, Submittals log).

## Operating Context

- Today's workflow: items appear in ACC; someone copies them into a per-project Excel log; the team adds its own columns there; a response is drafted, reviewed and uploaded to ACC; the contractor closes the item. The app removes the copy step and becomes the log.
- Existing Excel logs are imported (re-runnable during migration), then closed.
- NYA only ever has a plain user account on the owner's platform, never admin rights, so field and option names come from sync and exports, not admin APIs.
- Syncs run 06:00-20:00 Pacific every 10 minutes, plus a nightly full sync; outside those hours only "Sync now" or opening a view refreshes.
- Several people edit NYA columns at once: cells lock while someone edits, and changes reach other open tables within about a second.

## Capabilities and Constraints

- Everything is per project: its own connection, people, roles, field names, views, highlight rules, log formats. Nothing project-specific is hard-coded.
- Terminology: RFI, submittal, revision ("rev N", superseded), increment (INC 1-6 on the first project), "With NYA now" / "Open, with others" / "Closed" / "All", Received by NYA, Responded by NYA, NYA review due (business days), ball in court, Accept / Reject (shared decisions), NYA columns, Person column (team, first = lead), Engr.
- Never show internal IDs (UUIDs, row keys) in the UI. A field whose name is unknown still shows with a neutral label ("Unnamed field 1"); a field holding data is never hidden just because it lacks a name.
- Failures are loud: anything that couldn't be read, named, matched or saved is shown with a visible warning, never quietly dropped. Graceful degradation still says what degraded.
- Void, draft and private items are ignored everywhere (no group, count or notice).
- Sources: ACC now; Procore, contractor email/PDF and Excel logs are expected later, so features stay behind a source boundary.
- Undecided: sources beyond ACC; a review/approval workflow for NYA responses inside the app.

## Brand Commitments

- NYA's brand green is already in the app (`#4c9f49` for marks / logo, `#2f6e2d` for green text and buttons; user confirmed 2026-12-08). Logo and brand assets live on the firm share at `M:\Logo`; read them before any further brand work and never invent brand colours or logos.

## Evidence on Hand

- Real project data: the first project (a hospital tower, all increments) in production with thousands of RFIs and submittals.
- NYA's existing Excel logs (INC 3 log, Submittals log) define the export shapes.
- No testimonials, metrics or case studies exist; do not invent any.

## Product Principles

1. **The log is the truth people act on.** Complete and correct data beats features; anything missing or uncertain is shown and explained, never hidden.
2. **Show what's with NYA first.** The default view answers "what do we owe, and what's overdue" before anything else.
3. **Work like the Excel log, without the copying.** Familiar columns, keyboard editing and exports that paste straight into NYA's formats.
4. **Names, not IDs; plain words, not codes.** People see names, initials and readable labels; error codes and raw platform text stay with Admins.
5. **Shared by the team, safe to undo.** Decisions and NYA values are shared; every risky action says who it reaches and offers Undo.

## Accessibility & Inclusion

WCAG 2.2 AA is required: contrast, full keyboard operation (grid editing, pickers, dialogs), visible focus, and screen-reader names for icon-only controls.
