# Personal data

What the app stores about people, why, who can see it, and how to answer a data request.
Everything lives in the one Postgres database `cadocmgr` (tables named below, see `backend/db.py`),
plus browser caches on users' machines.

## What is stored

| Data | Where | Why |
|---|---|---|
| ACC people: name, company, ACC user id | `people` | show names instead of ids for assignees, managers, co-reviewers |
| RFI content as ACC returns it: question, answers, assignees, creator, dates | `rfis.data` | the views and exports |
| RFI comments and trimmed activity logs (who changed what, when) | `rfi_derived.comments`, `rfi_derived.activity_entries` | "Received by NYA" dates, field names, review context |
| Project members: email (`user_key`), display name, initials, role, Entra object id, who added them | `project_members` | per-project access, initials in logs |
| The ACC account connected to a project: name, email, ACC user id, who connected it | `acc_identity` | prove which account syncs; shown to managers |
| ACC tokens of that account, sealed with `TOKEN_ENC_KEYS` | `acc_credentials` | syncing |
| In-flight ACC sign-in: admin email(s) | `oauth_states` (deleted when used or expired) | bind the OAuth callback to the admin who started it |
| Who decided Accept/Reject, and when | `review_decisions.decided_by`, `view_decisions.decided_by` | shared review |
| Who created/changed views, rules, catalog names, projects (`created_by`, `updated_by`, `owner_key`) | `views`, `highlight_rules`, `catalog_*`, `projects` | accountability, private views |
| Last visit per user and view (Entra object id) | `user_visits` | "new since your last visit" |
| Audit trail: user email, action, details | `audit_log` | who changed members, connections, settings |

Firm roles (`FIRM_ADMINS`, `FIRM_PRINCIPALS`) are emails in app settings, not in the database.

## Who can see it (`backend/access.py`)

| Role | Sees |
|---|---|
| Admin (firm) | everything in every project, archived ones too |
| Principal (firm), not assigned | RFIs, names, comments, activity, decisions of every non-archived project (view + export) |
| Principal assigned, PM | the above for their projects, plus members, the audit log and the connected ACC account's name and email |
| Staff | RFIs, names, comments, activity, decisions of their projects (view, export, decide) |
| Anyone else signed in | nothing (unknown projects answer 404) |

Raw ACC/sync error text is shown to Admins only. Exports (Excel) leave the app with whatever the
user exported; they are then the user's responsibility.

## Retention

- Nothing is deleted on a schedule. Archived projects keep all their data (only Admins see them).
- ACC people are never deleted (old RFIs and logs must still show who did the work). Removing a
  project member deletes the member row; the removal is audited and the audit row keeps the email.
  A per-project active/inactive flag is planned to replace deletion (check: not built yet).
- Disconnecting ACC deletes the project's tokens; the account's name and email stay in
  `acc_identity` (marked disconnected) and in the audit log.
- RFIs deleted in ACC stay stored and are flagged, not removed.
- The audit log is kept forever and the app role can still change it (check: P5, revoke
  UPDATE/DELETE in prod).
- Azure backups: point-in-time copies for the server's retention period (check: 7 days).

## Browser

- Sign-in tokens (MSAL) live in `sessionStorage` (gone when the tab closes).
- Cached views (IndexedDB), names, settings and the last project (localStorage) make pages show at
  once. **Sign out** clears the cached views, names and settings of every project. Closing the
  browser without signing out leaves them on that machine. Caches are keyed by the signed-in user:
  at sign-in, other users' cached entries on that browser are deleted. On shared PCs, sign out.

## Backups and dumps

A dump (`pg_dump`, `backups/*.json` snapshots, exports) holds personal data, and dumps also hold
the sealed ACC tokens.

- Never store a dump next to the `.env` or anywhere the `TOKEN_ENC_KEYS` are: dump + keys =
  working ACC tokens.
- Store dumps only on encrypted storage the firm controls (BitLocker disk, firm OneDrive /
  SharePoint with restricted access, or an Azure storage account with access limited to
  operators). Never in git (`backups/` is git-ignored; keep dumps there or outside the repo), email or chat.
- Delete a dump when its purpose (restore drill, a migration) is done; note where any kept dump
  lives.

## Handling a data request (access, correction, deletion)

1. Confirm the requester's identity and which projects they are asking about; log the request
   (date, who, what) outside the app.
2. Find the data (read-only `psql`, `SET default_transaction_read_only = on`):
   ```sql
   SELECT project_id, user_key, display_name, initials, role, added_at
     FROM project_members WHERE lower(user_key) = lower('<email>');
   SELECT project_id, user_id, name, company FROM people WHERE name ILIKE '%<name>%';
   SELECT project_id, at, action FROM audit_log WHERE by_user ILIKE '<email>';
   SELECT project_id, count(*) FROM view_decisions WHERE decided_by ILIKE '<email>' GROUP BY 1;
   ```
   ACC content (RFIs, comments, activity) comes from ACC: the person's data there is owned by the
   ACC project owner; our copy follows the next sync.
3. Access: export the rows above to a file and send it through a secure channel.
4. Correction: names of ACC people change in ACC and follow on the next sync. Member initials: a PM or
   Admin edits them on the setup page; a wrong member name: remove and add the member again.
5. Deletion: remove project membership on the setup page. Deleting names from RFI history,
   decisions or the audit log breaks the record other people rely on; agree it with the firm's
   privacy owner first (check: who that is), then do it as an audited, reviewed SQL change, and
   remember backups keep the old data until they expire.
6. Reply within the deadline the firm's policy sets (check: deadline).
