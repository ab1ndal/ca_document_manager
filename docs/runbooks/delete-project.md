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
- the scheduler, the sync coordinator, the view pre-warm and the firm responses headline skip
  it. A sync already running stops at its next batch (its per-batch check reads the project
  as unknown) and ends `skipped` (error `project_deleted`, its `sync_runs` row
  `interrupted`); backfills stop at their next batch's pick check;
- `/api/health` (worst-of, `disconnected`), Admin health / overview / coverage / project status
  and the sync-run lists leave it out; a person's project list on Admin -> People too;
- the audit log keeps every row (append-only); the Activity log still names the project.

Its id stays taken: "New project" with the same id answers `project_exists` until a purge.
Other app instances: every request re-reads the project row (404 at once); their cached
runtime, sync coordinators and pre-warm state are dropped at the scheduler's next tick (the
syncable list forgets runtimes of projects no longer listed), at the end of a sync run there,
or when a pre-warm pass starts (no pre-warm build and no `view_prewarm_recent` write for a
deleted project). Open live streams end at their next `bye` (8-12 min).

Firm people: a person whose only project rows are in deleted projects can be marked "Not NYA
staff" (deleted projects don't count as "on projects"), and firm initials checks ignore
deleted projects (a new firm value is not reserved in them; after a restore the person's
row there shows the firm initials, which may then clash with someone in that project: check
the project's People list).

## Restore (by hand)

No restore in the app. With the user's OK, against the live database (read-write session):

```sql
BEGIN;
UPDATE projects SET deleted_at = NULL, deleted_by = NULL, updated_at = now()
WHERE id = '<pid>' AND deleted_at IS NOT NULL;
INSERT INTO audit_log (at, by_user, project_id, action, detail, detail_bytes)
SELECT now(), '<your upn>', '<pid>', 'project_updated', d, octet_length(d::text)
FROM (SELECT '{"changes": {"restored": true}}'::jsonb AS d) x;
COMMIT;
```

The project comes back exactly as it was (status, connection, views); `updated_at = now()`
makes every instance rebuild its runtime from the row. If it was syncable, the scheduler
picks it up on its next tick; an ACC token that expired meanwhile needs a reconnect
on its setup page.

## Purge (by hand, later)

Only for a project deleted in the app (`deleted_at IS NOT NULL`), with the user's OK, after a
backup (`docs/runbooks/restore.md`). The audit log is append-only (migration 17 trigger): its
rows for the project stay, never delete them.

1. Check: `SELECT id, name, deleted_at, deleted_by FROM projects WHERE id = '<pid>';`
2. In one transaction (`BEGIN; ... COMMIT;`), `DELETE FROM <table> WHERE project_id = '<pid>'`
   for each table keyed by the project (migrations 1-28; children before parents):

   `cell_locks`, `internal_values`, `internal_columns`, `view_decisions`, `review_decisions`,
   `views`, `highlight_rules`, `catalog_options`, `catalog_fields`, `catalog_versions`,
   `attribute_labels`, `history_attempts`, `attachment_crawl`, `rfi_derived`, `rfis`,
   `submittal_revisions`, `submittal_crawl`, `submittal_derived`, `submittal_lookups`,
   `submittals`, `submittal_sync_state`, `item_kind_state`, `sync_state`, `sync_runs`,
   `people`, `user_visits`, `app_config`, `oauth_states`, `directory_people` and
   `directory_initials` (deferred foreign keys between them: same transaction),
   `project_members`;

   then the connection rows keyed by the project id in `id`: `DELETE FROM acc_credentials
   WHERE id = '<pid>'`, `DELETE FROM acc_identity WHERE id = '<pid>'`; last
   `DELETE FROM projects WHERE id = '<pid>' AND deleted_at IS NOT NULL`. Never `audit_log`.
   A migration after 28 may add a table: compare the list above with this query first (any
   table it names that the list lacks gets the same delete):

   ```sql
   SELECT table_name FROM information_schema.columns
   WHERE column_name = 'project_id' AND table_schema = 'public' AND table_name <> 'audit_log';
   ```
3. After the purge the id is free again.
