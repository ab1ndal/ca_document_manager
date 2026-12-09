# Runbook: deleted projects (soft delete, restore, purge)

Plan: `docs/superpowers/plans/2026-12-08-delete-project.md`. Migration 28.

## What "Delete project" does

An Admin deletes a project on Project setup -> Delete project (confirmation dialog + a 2-second
hold), or `DELETE /api/projects/{pid}`. The server sets `projects.deleted_at` / `deleted_by`
and writes the audit row `project_deleted` `{name, status}`. Nothing else changes: RFIs,
submittals, views, decisions, NYA columns and values, people, members, ACC tokens, sync history
and the audit log all stay. `status` is left as it was.

From then on the project reads as unknown everywhere (`Store.get_project` -> None,
`Store.list_projects` leaves it out), for everyone, Admins included:

- gone from `/api/projects`, the project switcher and picker; every `/api/projects/{pid}/...`
  route answers 404 (old links and bookmarks too); the OAuth callback refuses it;
- the scheduler, the sync coordinator (a running sync finishes its run; nothing starts again),
  the view pre-warm and the firm responses headline skip it;
- `/api/health` (worst-of, `disconnected`), Admin health / overview / coverage / project status
  and the sync-run lists leave it out; a person's project list on Admin -> People too;
- the audit log keeps every row (append-only); the Activity log still names the project.

Its id stays taken: "New project" with the same id answers `project_exists` until a purge.
Other app instances drop their cached runtime on their next read (every request re-reads the
project row); open live streams end at their next `bye` (8-12 min).

## Restore (by hand)

No restore in the app. With the user's OK, against the live database (read-write session):

```sql
BEGIN;
UPDATE projects SET deleted_at = NULL, deleted_by = NULL WHERE id = '<pid>' AND deleted_at IS NOT NULL;
INSERT INTO audit_log (at, by_user, project_id, action, detail, detail_bytes)
SELECT now(), '<your upn>', '<pid>', 'project_updated', d, octet_length(d::text)
FROM (SELECT '{"changes": {"restored": true}}'::jsonb AS d) x;
COMMIT;
```

The project comes back exactly as it was (status, connection, views). If it was syncable, the
scheduler picks it up on its next tick; an ACC token that expired meanwhile needs a reconnect
on its setup page.

## Purge (by hand, later)

Only for a project deleted in the app (`deleted_at IS NOT NULL`), with the user's OK, after a
backup (`docs/runbooks/restore.md`). The audit log is append-only (migration 17 trigger): its
rows for the project stay, never delete them.

1. Check: `SELECT id, name, deleted_at, deleted_by FROM projects WHERE id = '<pid>';`
2. In one transaction, delete the project's rows from every table with a `project_id` column
   (except `audit_log`), then the connection rows (`acc_credentials`, `acc_identity` and
   `oauth_states` keyed by the project id) and last the `projects` row. List the tables with:

   ```sql
   SELECT table_name FROM information_schema.columns
   WHERE column_name = 'project_id' AND table_schema = 'public' AND table_name <> 'audit_log';
   ```

   Directory initials and people rows are guarded by deferred foreign keys: delete
   `directory_initials` and `directory_people` in the same transaction.
3. After the purge the id is free again.
