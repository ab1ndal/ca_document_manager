# CA Document Manager v2 — remaining tasks (as of 2026-11-30)

Branch: `v2` (created 2026-12-01 from `feat/v2-sync`). v1 is frozen on `main` (tag `v1-final` = 230b586) and
stays live on Render/Vercel; no further v1 work and no merges into `main`. Azure deploys from `v2`;
releases are tagged `v2.x.y`.

## Waiting on the user
1. ~~ACC RFI export file~~ — done 2026-11-30: summary report imported (14 attribute names,
   61 option labels, 14 people). Export is capped at the newest 2,000 RFIs (project has 6,483).
2. ~~Security: plain-text ACC credentials in master sheet~~ — dropped by the user.
3. **"Unable to expand panels"** — clarified 2026-12-01: clicking an RFI cell does not show the full
   question text (truncated cell). Fix = click-to-open RFI detail panel (item 8) — built 2026-12-01
   (spec `docs/superpowers/specs/2026-12-01-rfi-detail-panel-design.md`); user to confirm in the browser.
4. **Browser checklist** (sign-in, INC 3 contents, Accept/Reject/Undo, two-tab conflict, Export
   Excel + Export for INC 3 log, Mark all seen, non-admin view, offline banner, slow network,
   zip download).
5. Decide on remaining UI fixes (below).

## Direction (2026-11-30)
The app becomes an NYA-internal **multi-project CA log**: per-project setup (name, connector,
roles, scope, base filters, highlight rules, "Received by NYA" definition, field catalog), nothing
project-specific in code. Order: projects + roles + setup → field catalog → shared condition
builder (base filters, scope, received date) → highlight rules → Submittals / other connectors.
Draft highlight-rules design: `docs/superpowers/specs/2026-11-30-highlight-rules-design.md`
(to be reworked onto the per-project model). Table scope today = open RFIs assigned to the
connected account, so "Open (Answered)" flags cannot show until scope becomes configurable.

## Multi-project build status (2026-11-30)
Piece 1 (projects + roles + setup) is **done**: plan `docs/superpowers/plans/2026-11-30-projects-roles-setup.md`,
ledger `.superpowers/sdd/2026-11-30-projects-roles-setup/progress.md`. UCSF is registered in cadocmgr and
its view snapshot is identical to the pre-build baseline. Branch not pushed yet; final whole-branch review pending.
Next, per "Direction": piece 2 field catalog, piece 3 shared condition builder (base filters, scope, received
date), piece 4 highlight rules, then Submittals / other connectors.

Known limits of piece 1:
- `ACC_SEMAPHORE` is process-wide, shared by all projects (the token refresh lock is per project).
- `unregister-existing` stays available until another project has data.
- UCSF's ACC project shows "Chosen (name not recorded)" until an Admin re-saves the same pick on the setup page (a same-pick save is allowed while locked).
- ACC region is saved with the platform project but unused: the client always calls the US base URL
  (`developer.api.autodesk.com`), so a non-US (e.g. EMEA) hub would not work yet.
- A new project needs the owner's ACC admin to add our APS client id under Custom Integrations.

## Engineering
6. **Restart the local API** after the catch-up full sync (started 2026-11-30 10:05 PT) so
   today's fixes (stale banner, admin-only flag note) are live.
7. **Activity-log + attachment-folder crawl** completes over the next few full syncs
   (600 RFIs/run cap); confirm people coverage afterwards.
8. **Remaining UI fixes from the critique:** one Refresh button with admin actions (Full sync,
   Reconnect, Disconnect) in a menu; denser rows; drop row tint + legend; saved-search chip
   instead of raw query text; continuous scroll vs paging. (Click-to-open RFI detail panel: done
   2026-12-01 — question, responses, people, details, attachments, stored-date history.)
9. **Not-yet-shown ACC data:** attachment file list and computed days open / overdue are in the
   detail panel (2026-12-01). ~~RFI comments + activity history~~ — done 2026-12-01: the activity
   crawl now keeps the full entries per RFI and reads `GET rfis/{id}/comments` in the same capped
   per-RFI crawl (re-read when `updatedAt` / `commentsCount` change; `commentsCount` 0 = no call;
   existing RFIs back-fill under the 600/24 per-run cap; failures = sync warning only; migration 6
   adds `rfi_derived` columns). The panel shows "Comments" and "History" (who, what, when in PT,
   names resolved server-side, collapsible). Needs a **live check** after the next full sync: the
   comments path/paging come from the APS docs, and the activity `verb` / `propertyName` values are
   not live-verified (unknown properties are hidden, unknown verbs read "Updated").
   Decision (review 2026-12-01): activity entries are stored **trimmed** — `{id, published, actor,
   verb, differences}` plus an `rfi` snapshot cut to the condition-builder leaves (status, people
   and role fields, type, custom attributes, locations, due date, priority, impacts,
   discipline/category); long text (question, responses, official response, description...) is
   dropped. The keep-list is `backend/history.py:ACTIVITY_SNAPSHOT_KEYS`. People names are harvested
   from the full entries before trimming. A comments breaker stops the comments part of a run
   after 5 refusals in a row (non-404 4xx / auth expired); a batch the DB refuses skips itself.
   Still missing: **ball-in-court** (no stored field). Also:
   attachments — done 2026-12-01: "Download all" (table + panel) zips every file of the RFI folder
   (`<RFI #>/<name>`, duplicates "name (2).ext", sub-folders skipped, 50 files / 500 MB -> 413
   `too_large`, 3 parallel fetches streamed to temp files, 200 s server deadline; failed or
   not-in-time files listed in "missing files.txt"; route `POST /rfis/{id}/attachments/zip`, the old
   `/download-zip` is gone); the panel lists each file with its own download (opaque ref resolved
   against the RFI's own folder, `export`; a stale name re-reads the folder), and reads the folder on
   open only when a sync has not stored the names yet. Sizes/dates show only after such a live read
   (sync stores names only). Browser-check both. The table shows
   the raw RFI type id if the "RFI Type" column is enabled (the panel shows the type name).
10. **Per-engineer summary** (open/overdue per engineer, like rows 1–2 of the master sheet).
11. **"Updated since last visit" gap:** optional `acc_data_changed_at` column so a change synced
    after a user's visit is never missed (smaller now with on-open refresh + 24 h window).
12. **Task 11 docs:** run commands, env vars (`SYNC_EVERY_SECONDS`, `FULL_SYNC_EVERY_SECONDS`,
    `PG_*`, `ENTRA_*`, `AUTH_MODE`), import scripts, rollback (v1-legacy, Upstash kept 2 weeks,
    config backup in `backups/`), desktop exe retired (launchers + pywebview/pythonnet/pyinstaller removed from v2, 2026-12-01; unused in v1 too; `main` stays frozen).
13. **Deferred review minors** from the paused session's ledger
    (`.superpowers/sdd/2026-11-25-search-reliability/progress.md`).
14. **Code-review pass** over the whole branch before merge.
14a. **In-app RFI assignment suggestions** (user, 2026-12-01; details to be defined later). Based on the
     user's prototype `backend/test_assignment.py` + `backend/tests_assignment.py` (untracked;
     embeds RFI title + question, matches people's skill lists). Prerequisite: every person on the
     project added first, with their initials. No people/initials in code.

## Deployment (later, needs user confirmation for each Azure resource)
15. Azure hosting for API + frontend (same region as `nya-codesearch-cus`), Entra redirect URIs,
    single DB `cadocmgr` (renamed from `cadocmgr_dev` on 2026-12-01; no separate dev DB), `/api/health` alert on `stale=true`, re-measure view latency in-region
    (laptop: ~0.9 s; expect tens of ms).
16. Side-by-side run v1 vs v2 (v1 on `main`, v2 on Azure from `v2`); check whether v1 and v2 share
    UCSF's ACC token chain (refresh tokens rotate — only one app may refresh it; stop v1's ACC
    sync at cutover if shared); retire Render/Vercel/Upstash only after users accept v2.

## Housekeeping
17. Delete leftover folder `../cadm-wt/uiux` (locked file); temp preview files
    `frontend/preview.html`, `frontend/src/__preview.jsx` (untracked; the latter stale since Task 10); untracked
    `backend/test_assignment.py`, `backend/tests_assignment.py`, `frontend/src.zip` (user's —
    ask before deleting); other session's `../cadm-wt/task4` worktree.
18. ~~Archived test project `zz-setup-test`~~ — deleted from cadocmgr 2026-12-01 (project, member, audit rows).
