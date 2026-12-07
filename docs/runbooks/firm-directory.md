# The NYA list (firm people directory) and Microsoft Entra

Operator notes for the NYA list: the firm's people, read from Microsoft Entra, that projects assign
staff from. Code: `backend/entra_directory.py` (Graph client), `backend/entra_people.py` (Entra user
mapping, CSV parsing, refresh plan), `backend/firm_refresh.py` (refresher, lease, daily loop),
`backend/firm_rules.py`, `backend/app_people.py` (routes), `backend/people_cli.py` (CLI). Tables
`firm_people`, `firm_initials`, `firm_directory_sync` (migration 25). Plan:
`docs/superpowers/plans/2026-12-05-people-directory.md`.

Git Bash: prefix `az` calls that take resource ids with `MSYS_NO_PATHCONV=1`.

## 1. What it does

- The NYA list is the master list of NYA people. Projects assign people from it; each project keeps
  its own active / inactive flag per person, and its own outside people and companies.
- The list fills from two places: Microsoft Entra (Graph, daily) or the Entra admin center's
  "Download users" file (CSV upload). Both only **add** people ("To review") and **flag** accounts
  ("Entra account disabled", "Not in Entra any more"). A refresh never changes a firm status, a review
  answer, a name override or initials, and never deletes anyone.
- Admins (`FIRM_ADMINS`) review the list on the firm page: Admin -> People ("NYA people"). Review
  answers: keep ("NYA staff") or leave out ("Not NYA staff", reversible: "Bring back to review").
  Firm statuses: "Active", "Inactive at NYA" (no project access; env Admin / Principal keep their firm
  role), "Left NYA" (no sign-in to the app at all, env Admins / Principals included: 403
  `left_company`).
- PMs may add a not-yet-reviewed person to a project; that person stays "To review" (audited
  `firm_person_assigned_unreviewed`) and gets project-only initials until an Admin keeps them.

## 2. Settings (App Service app settings)

| Setting | Values | Notes |
|---|---|---|
| `FIRM_DIRECTORY_SOURCE` | `off` (default) \| `graph` | `off`: no Graph call ever; CSV upload and manual adds still work. `graph`: the daily refresh loop runs and "Refresh now" reads Graph. Anything else is a startup error. This is also the **immediate kill switch** |
| `FIRM_DIRECTORY_REFRESH_HOUR` | `0`-`23`, default `5` | Pacific hour the daily refresh is due from. The loop checks every 15 minutes; once a day after it succeeds; after a failure at most once an hour |
| `FIRM_EMAIL_DOMAINS` | e.g. `nyase.com` (comma list) | only feeds the review suggestion "Email outside <domain>"; never filters anything out |

Do **not** set `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` or `AZURE_TENANT_ID` as app settings: the Graph
client uses `ManagedIdentityCredential` (system-assigned) on App Service (`WEBSITE_HOSTNAME` set) and
`AzureCliCredential` locally, never `DefaultAzureCredential`, so such a setting would not be used, but
it would confuse the identity checks below.

Changing an app setting restarts the API (a few seconds; open tabs reconnect).

## 3. Before IT grants the permission: the CSV path

Works with `FIRM_DIRECTORY_SOURCE=off`. Nothing in Entra changes.

1. An Entra admin (User Administrator or Global Reader is enough) opens the Entra admin center ->
   Users -> All users -> **Download users**, and saves the file. It holds names, emails, job titles:
   keep it under `backups/` (git-ignored) or outside the repo, and delete it after the import.
2. In the app: Admin -> People -> "Upload users file". It checks the file first ("Checking the
   file…") and shows what would change; "Import" then sends the same file again and applies it.
   Needed columns: **Object ID** and **User principal name**; the rest (display name, first / last
   name, mail, user type, job title, department, account enabled / block sign-in, created) are read
   when present. UTF-8, at most 5 MB. Guests are skipped.
3. Same from the command line (local database unless `ENV_FILE=.env.production PG_ALLOW_REMOTE=1`
   with the user's OK):
   ```bash
   poetry run python -m backend.people_cli firm-refresh --csv backups/users.csv            # dry run
   poetry run python -m backend.people_cli firm-refresh --csv backups/users.csv --confirm --by <upn>
   ```

A CSV never marks anyone "Not in Entra any more" (a downloaded file may be filtered) and never
re-links an existing row to a different Entra account.

## 4. The IT step: grant `User.Read.All` to the API's managed identity

Once; the build never waits for it. Who: an Entra **Privileged Role Administrator** (or Global
Administrator). What it allows: the API (`nya-cadocmgr-api`) reads every user's profile in the
tenant (read-only, no mail, no files). No secret is created.

Check first that the API runs as its system-assigned identity and has no `AZURE_*` settings
(read-only):
```bash
MSYS_NO_PATHCONV=1 az webapp identity show -g projectfinder -n nya-cadocmgr-api
MSYS_NO_PATHCONV=1 az webapp config appsettings list -g projectfinder -n nya-cadocmgr-api \
  --query "[?starts_with(name,'AZURE_')].name"
```
Expect `type: SystemAssigned`, a `principalId`, no `userAssignedIdentities`, and an empty name list.
Otherwise stop: the grant below and the Graph client must name the same identity.

Grant, in PowerShell 7 with the Microsoft Graph PowerShell module (`Install-Module Microsoft.Graph
-Scope CurrentUser` once):
```powershell
Connect-MgGraph -Scopes "Application.Read.All","AppRoleAssignment.ReadWrite.All"
$mi    = Get-MgServicePrincipal -Filter "displayName eq 'nya-cadocmgr-api' and servicePrincipalType eq 'ManagedIdentity'"
$graph = Get-MgServicePrincipal -Filter "appId eq '00000003-0000-0000-c000-000000000000'"
$role  = $graph.AppRoles | Where-Object { $_.Value -eq 'User.Read.All' -and $_.AllowedMemberTypes -contains 'Application' }
New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $mi.Id -PrincipalId $mi.Id -ResourceId $graph.Id -AppRoleId $role.Id
Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $mi.Id   # verify: one row, Microsoft Graph, User.Read.All
```
If the filter finds no identity: the App Service's system-assigned identity must be on (App Service ->
Identity -> System assigned -> On); its object id is on that page
(`Get-MgServicePrincipal -ServicePrincipalId <object id>`).

Then, with the user's OK, set `FIRM_DIRECTORY_SOURCE=graph` (optionally `FIRM_EMAIL_DOMAINS`):
```bash
MSYS_NO_PATHCONV=1 az webapp config appsettings set -g projectfinder -n nya-cadocmgr-api \
  --settings FIRM_DIRECTORY_SOURCE=graph
```

**Grant delay.** Azure caches managed-identity tokens for up to about 24 hours, and a restart does
not get a new one. Until the cached token expires, "Refresh now" shows: "The app can't read
Microsoft Entra yet. IT needs to grant it the User.Read.All permission; if they granted it recently,
it can take up to a day to work. Until then, upload the users file." (`graph_forbidden`). The app
retries at most once an hour. This is expected for up to a day after the grant.

## 5. Verify

- In the app: Admin -> People shows the source line "From Microsoft Entra · refreshed today 5:02 AM
  · Refresh now". "Refresh now" -> "Reading Microsoft Entra…", then the counts.
- From a shell with the same credential (locally your Azure CLI sign-in, not the API's identity):
  ```bash
  poetry run python -m backend.people_cli graph-check
  ```
  Prints only whether the Graph token's `roles` claim holds `User.Read.All` and when it was issued
  (Pacific); never the token. Exit 0 yes, 1 no, 2 no credential (`az login`). Run in the App Service
  SSH console it checks the managed identity itself.
- `GET /api/admin/health` (Admins) -> `firmDirectory`: `source`, `running`, `lastStatus`
  (`ok|warning|error`), `lastError` (a code, table below), `lastSuccessAt`, `lastFinishedAt`, `counts`,
  `stale` (true when the source is `graph` and no success for 36 h). The People tab shows the same
  as a banner: "The NYA list hasn't been refreshed from Microsoft Entra since <time>."
- One log line per run (numbers and codes only, never names, emails or object ids):
  `firm_refresh status=<code> trigger=<schedule|admin|cli> pages=<n> adds=<n> links=<n> updates=<n>
  missing=<n> ms=<n>` (logger `backend.firm_refresh`; see `docs/runbooks/observability.md`).

| Code | Meaning | Fix |
|---|---|---|
| `graph_no_credential` | no managed identity (Azure) / no `az login` (local) | turn the identity on / sign in |
| `graph_forbidden` | the token lacks `User.Read.All` | the IT step; a recent grant takes up to a day |
| `graph_unauthorized` | Graph refused the token (401 twice) | check the identity; retry later |
| `graph_throttled` / `graph_timeout` | Graph busy / the 240 s deadline | retried automatically, hourly |
| `graph_unreachable` | network | retried hourly |
| `graph_bad_next_link` / `graph_too_many_pages` / `graph_failed` | an unexpected Graph answer | nothing applied; look at the log line, retry |
| `refresh_failed` | our side failed; nothing applied | the log's exception |
| `lease_lost` (warning) | another instance's refresh took over | nothing to do |

A failed read applies nothing (never half a list). A refresh never marks more than max(5, half) of
the linked people "Not in Entra any more" at once (guard against a truncated answer).

## 6. Who can use this identity

Anyone who can run code as the web app can mint its Graph token: SCM / Kudu (Advanced tools, SSH)
access and the **Website Contributor** role (or Contributor / Owner) on `nya-cadocmgr-api` or above.
List them (read-only):
```bash
MSYS_NO_PATHCONV=1 az role assignment list --include-inherited \
  --scope $(MSYS_NO_PATHCONV=1 az webapp show -g projectfinder -n nya-cadocmgr-api --query id -o tsv) \
  --query "[].{who:principalName, role:roleDefinitionName, scope:scope}" -o table
```
Keep that list short; review it when someone leaves the IT team.

## 7. Revoke

1. Immediate: `FIRM_DIRECTORY_SOURCE=off` (app setting; restarts the API). No Graph call from then on.
   The stored NYA list stays and keeps working (assignments, initials, statuses, CSV uploads).
2. Then IT removes the app role (a cached token can still read Graph for up to a day; step 1 is
   what stops the app at once):
   ```powershell
   Connect-MgGraph -Scopes "AppRoleAssignment.ReadWrite.All"
   $mi = Get-MgServicePrincipal -Filter "displayName eq 'nya-cadocmgr-api' and servicePrincipalType eq 'ManagedIdentity'"
   Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $mi.Id      # note the Id of the User.Read.All row
   Remove-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $mi.Id -AppRoleAssignmentId <id>
   ```

## 8. First prune (once, after the first full import)

Admin -> People -> filter "To review". "Select suggested (N)" selects the rows the app suggests
leaving out (no first or last name, account disabled, email outside `FIRM_EMAIL_DOMAINS`): rooms,
shared mailboxes, service accounts. Check, then "Not NYA staff"; keep the rest ("Keep in the NYA
list"). Then check the chips "Initials needed", "Possible duplicates" and "Check: same person?" ("Same person" /
"New person"). Nothing is automatic and everything is reversible.

Offline alternative (a reviewer without the app):
```bash
poetry run python -m backend.people_cli firm-review-export --out backups/firm-review.json
# edit: move entries into "keep" / "leaveOut" (optional "inactive" / "left"), by UPN or email
poetry run python -m backend.people_cli firm-review --file backups/firm-review.json            # dry run
poetry run python -m backend.people_cli firm-review --file backups/firm-review.json --confirm --by <upn>
```

From then on the daily refresh only adds new hires ("3 people are new in the NYA list. Review them so
PMs can add them to projects.") and flags disabled / removed accounts; an Admin then marks "Left NYA"
(a disabled account can be temporary, so the app never does it by itself).

## 9. A project's people from a file (UCSF and other logs)

```bash
poetry run python -m backend.people_cli reserve-from-audit --project ucsf          # dry run
poetry run python -m backend.people_cli import --project ucsf --file backups/people-ucsf.json   # dry run
poetry run python -m backend.people_cli import --project ucsf --file backups/people-ucsf.json --confirm --by <upn>
```
`reserve-from-audit` finds members deleted before the directory existed (old audit rows, no member
row now) and re-adds those whose initials the audit recorded as inactive staff, so their initials
stay theirs; initials are never guessed ("initials unknown": add them to the import file). The import
file: `{"staff": [{email, role, initials?, inactive?, name?}], "outside": [{name, company?, email?,
initials?, inactive?}], "companies": [{label, initials?, inactive?}]}`; idempotent. Files are read
and written only when git-ignored (`backups/`).

## 10. A left Admin locked out (no other Admin)

Marking someone "Left NYA" stops every sign-in at once, env Admins included. The app refuses to mark
yourself or the last env Admin who has not left (`cannot_mark_self`, `last_admin`), so this needs
two Admins to go wrong. Recovery, in order:

1. Any other Admin: Admin -> People -> the person -> status "Active" -> "Save status".
2. No Admin can sign in: the operator, with the user's OK, against live:
   ```bash
   ENV_FILE=.env.production PG_ALLOW_REMOTE=1 poetry run python -m backend.people_cli \
     firm-status --email <their email> --status active                          # dry run
   ENV_FILE=.env.production PG_ALLOW_REMOTE=1 poetry run python -m backend.people_cli \
     firm-status --email <their email> --status active --confirm --by <your upn>
   ```
   Run it from a worktree of the deployed `main` (the CLI migrates on open). It prints the database
   host before writing and audits `firm_person_status_set`.
3. Only if the CLI cannot run: read-write `psql` on live, with the user's OK, one transaction:
   ```sql
   BEGIN;
   SELECT id, firm_status, version FROM firm_people
    WHERE upn = lower('<email>') OR email = lower('<email>');            -- exactly one row, 'left'
   UPDATE firm_people SET firm_status = 'active', status_at = now(), status_by = '<your upn>',
          version = version + 1, updated_at = now(), updated_by = '<your upn>'
    WHERE id = '<id from the select>' AND firm_status = 'left';            -- UPDATE 1
   INSERT INTO audit_log (at, by_user, project_id, action, detail)
   VALUES (now(), '<your upn>', NULL, 'firm_person_status_set',
           jsonb_build_object('person', '<id>', 'from', 'left', 'to', 'active', 'projects', 0,
                              'via', 'psql'));
   COMMIT;
   ```
   Never delete the row (projects, initials and history reference it).

If the person really left, also remove them from `FIRM_ADMINS` / `FIRM_PRINCIPALS` in the app
settings; the status alone already blocks them.

## 11. Rollback of the app version

Migration 25 only adds tables and one column; older code ignores them. Until the people directory
is deployed again: the old "Remove" deletes `project_members` rows again (their directory rows and
initials stay), and inactive / left people regain project access through their member rows (Entra
still refuses disabled accounts). Members added by older code get no firm link; it heals on the next
read after the re-deploy.

## 12. Release note (for the PR to `main`)

People directory and Person columns (migration 25, expand-only).
- New: the NYA list (Admin -> People, Admins only), filled from Microsoft Entra once IT grants
  `User.Read.All` (`FIRM_DIRECTORY_SOURCE=graph`), until then from the Entra users file; reviewed once
  by an Admin; firm statuses Active / Inactive at NYA / Left NYA ("Left NYA" stops every sign-in, env
  Admins and Principals included).
- Project setup: "Add people" picks NYA staff from the list, or adds an outside person or a company;
  "Mark inactive on this project" replaces Remove (nothing is deleted; "Make active again" undoes it).
- NYA columns: a Person column type (project-wide, an ordered team, first = lead) with a keyboard
  picker; "Convert to Person column" turns same-name Text "Engr" columns into one.
- Deploys with `FIRM_DIRECTORY_SOURCE=off` (default): the migration builds the list from today's
  members (all kept, initials reserved); the setup page works as before plus outside people and
  companies.
- Rolling back the app version: the old Remove deletes member rows again and inactive / left people
  regain project access until the directory is deployed again (section 11). A left Admin locked out:
  section 10.
