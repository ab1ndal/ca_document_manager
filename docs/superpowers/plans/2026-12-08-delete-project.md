# Delete a project (soft delete) — wave 3

Source: user review 2026-12-08 (`docs/feedback/2026-12-08-setup-review.md`, comment #2, "Wave 3").

## Decided (user, 2026-12-08)

- **Soft delete.** "Delete" hides the project on the portal for everyone, Admins included; its
  data stays in the database. A full purge is by hand (runbook `docs/runbooks/delete-project.md`),
  never from the app. The audit log keeps its rows (append-only, migration 17 trigger).
- Admin only (`manage_project`, i.e. firm Admins), audited `project_deleted`.
- Any project can be deleted (setup, active or archived).
- No restore in the UI; restore is a hand-run SQL in the runbook.
- UI: Project setup gets a "Delete project" danger section (own component) with a confirmation
  dialog that says what stops (syncs, views, links) and a long-press Delete button (~2 s hold,
  visible fill; Space / Enter held the same; release early cancels; accessible label + live text).

## How "deleted" is stored

`projects.status` is `CHECK (status IN ('setup', 'active', 'archived'))` (migration 3). A new
status value would need the CHECK dropped and re-added, and old code (a rollback) would meet an
unknown status. Instead **migration 28** adds two nullable columns (expand-only, passes
`tests/test_migrations_lint.py`):

```sql
SET LOCAL lock_timeout = '5s';
ALTER TABLE projects ADD COLUMN deleted_at timestamptz, ADD COLUMN deleted_by text;
```

`status` is left as it was (a restore = clearing the two columns, the project comes back exactly
as it was). The migration-list tests in `tests/test_store_contract.py` move to `... 27, 28` in
the same commit.

## The one choke point: the store's project reads

- `Store.get_project(pid)` -> None for a deleted project (exactly like an unknown one).
- `Store.list_projects(*, include_deleted=False)` -> live projects only; `include_deleted=True`
  only for naming audit rows (the admin Activity log resolves a deleted project's name).
- `Store.delete_project(pid, by)` (new): one transaction, sets `deleted_at` / `deleted_by`,
  audits `project_deleted` `{name, status}`; unknown or already deleted -> KeyError. Nothing else
  is touched (views, RFIs, members, people, tokens, cell locks all stay).
- `create_project` with a deleted project's id stays refused (`project_exists`): ids are never
  reused while the row exists (the purge frees it).
- `Store._firm_projects` (Admin -> People: a person's projects) leaves deleted projects out.

Because every route, the scheduler, the registry and the admin portal read projects through
these two methods, a deleted project disappears from:

| Place | How |
|---|---|
| `GET /api/projects`, project switcher, picker | `list_projects` |
| `/api/projects/{pid}/...` (every project route) | `project_access` -> `get_project` None -> 404 |
| OAuth callback | `get_project` None -> refused |
| `/api/health` worst-of + `disconnected` | `syncable_health` -> `list_projects` |
| Admin overview / health / coverage / responses headline | `list_projects` / `get_project` |
| Admin sync-runs list / summary | runs filtered to live projects |
| Scheduler (interval + nightly full) | `ProjectRegistry.syncable` -> `list_projects` |
| Running coordinator | `_pick_still_valid` re-check under the lock: `get_project` None -> `skipped` |
| Pre-warm (startup, after syncs / writes) | `syncable`; the delete route also drops the project's runtime and pre-warm state (`ProjectRegistry.forget`, `GroupPrewarmer.drop`) |
| Firm daily headline | `_firm_daily` -> `get_project` None |
| Browser events project id | `client_events` -> `list_projects` |
| CLIs (`sync`, `conditions_cli`, ...) | `get_project` None -> "not found" / exit 2 |

A sync already running when the delete lands stops at its next batch (`_Run.guard` /
`RunRecord.guard` read the project as unknown: `ProjectGone`, result `skipped`, error
`project_deleted`, run row `interrupted`); nothing starts again. Other instances drop the
runtime, kind coordinators and pre-warm state at their next scheduler tick, sync end or
pre-warm pass (review round).

## Route

`DELETE /api/projects/{pid}` (`project_access("manage_project")`): `store.delete_project`,
`registry.forget(pid)` (pop the runtime and its coordinators' references, drop pre-warm state),
`GENERATIONS.forget`; `200 {"deleted": true}`. A second delete -> 404 (the project is unknown).

## Frontend

- `lib/api.js`: `deleteProject(projectId)`.
- `components/setup/DeleteProjectSection.jsx` (new): Admin only (`manage_project`). Danger
  section, a "Delete project..." button opening a dialog: what stops (syncs, views, saved links;
  data kept, only support can bring it back), the project name, Cancel, and the long-press
  `HoldToConfirmButton` (2 s fill; pointer and Space / Enter; early release cancels with a live
  "Hold to delete" hint; `aria-describedby` + a polite live region with progress words).
  On success: toast + back to the project picker (the app reloads the project list).
- `ProjectSetupPage.jsx`: mounts the section last, after the status section.
- Tests (vitest): hold completes after 2 s (fake timers), early release cancels, keyboard hold,
  dialog wording, calls the API and the `onDeleted` callback.

## Tests (backend)

- Store contract (both stores): delete hides from get/list, `include_deleted`, audit row, second
  delete KeyError, id not reusable, firm person's projects leave it out.
- Routes: Admin deletes (200, audited), PM / Principal 403 or 404, afterwards every project route
  404, `/api/projects` and admin overview leave it out, `/api/health` ignores it.
- Registry: `syncable` skips a deleted project; `forget` drops runtime + pre-warm.
- Migration 28 shape (`problems(sql) == []`).

## Docs

CLAUDE.md (route + concept lines), runbook `docs/runbooks/delete-project.md`,
`backend/VERSION` 2.2.0.
