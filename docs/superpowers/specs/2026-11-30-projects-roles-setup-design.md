# Piece 1 — Projects, roles and admin setup (design)

Date: 2026-11-30 · Branch: `feat/v2-sync` · Parent: `2026-11-30-multi-project-platform-overview.md`

## Intent

Turn the single-project app (UCSF, wired through `ACC_PROJECT_ID`) into one that hosts many
projects, each with its own platform connection, people and roles. Launch goal 2: an Admin can
set up a new project (next one due in a few weeks, platform unknown). UCSF must keep working
throughout and becomes the first project's data.

## Goals

- Many projects in one deployment; a header switcher; each user sees only projects they may see.
- Per-project platform connection (ACC at launch), each signed in with the owner-provided login.
- Per-project roles PM / Staff managed in the app; firm-wide Admin / Principal from server
  settings.
- Admin-only setup page (functional, not guided).
- UCSF moved over without a new Autodesk sign-in and without downtime.

## Non-goals

- A People page or UI for firm-wide roles (the user supplies those lists).
- Guided / self-service setup for non-admins (after launch).
- A second connector (none known yet). Submittals (launch goal 3, later).
- Scope, base filters, field catalog, received date, highlight rules — pieces 2–4. Until they
  land, UCSF keeps today's hard-coded behaviour and a new project shows "Setup incomplete".

## Anti-goals

- Storing platform usernames or passwords. Only OAuth tokens are stored.
- One project's broken connection or slow sync affecting another project.
- Any user seeing a project they have no right to (including via API by guessing ids).
- Project data in code, or people's emails in the repository.

## Constraints

- NYA only ever has a plain **user** login on the platform. The owner's ACC account admin must
  add our APS client id under **Account Admin → Custom Integrations** before the API can read
  their project. This is an owner-side step per project and goes on the setup checklist.
- Sign-in stays Microsoft Entra (NYA tenant). Entra app roles are no longer used for
  authorization (decision C); any NYA account may sign in.
- v2 never stops working; sync keeps its current pattern (scheduler at intervals + fast delta
  on open), now per project.

## Roles

| Can… | Admin | Principal | PM | Staff |
|---|---|---|---|---|
| Create projects, connect/reconnect platform | ✓ | | | |
| Add people, set PM/Staff (on the project) | ✓ | ✓ own | ✓ own | |
| Edit project settings (scope, filters, fields — pieces 2–3) | ✓ | ✓ own | ✓ own | |
| Highlight rules, Accept/Reject, export | ✓ | ✓ own | ✓ own | ✓ own |
| See + export projects they're not on (read-only) | ✓ (full) | ✓ | | |

- **Admin, Principal**: firm-wide, from server settings `FIRM_ADMINS`, `FIRM_PRINCIPALS`
  (comma-separated NYA emails; `.env` / Azure app settings; restart to apply). Matched
  case-insensitively against the Entra `preferred_username`/`upn`.
- **PM, Staff**: per project, stored in the database. "own" = projects they're assigned to.
- A Principal on a project they're not assigned to: view + export only.
- No role and no project → sign-in works, page says "You're not on any projects yet — ask an
  Admin or your PM."

## Approaches considered (roles)

A. Firm-wide in Entra, project roles in app · B. everything in Entra groups · **C. everything in
the app (chosen by the user)**, refined: firm-wide lists live in server settings supplied by the
user, project roles in the database with UI.

Connections: per-project (user: each owner provides a different login). A shared connection was
rejected.

## Data model (new tables; existing tables already carry `project_id`)

- `projects` — `id` (internal, short slug-like text, e.g. `ucsf-hdh`), `name`, `connector`
  (`acc`), `connector_settings` jsonb (ACC: `hub_id`, `project_id`, `region`), `item_kinds`
  (`["rfi"]`), `status` (`setup` | `active` | `archived`), `created_at/by`, `updated_at/by`.
- `project_connections` — per project: tokens (`access_token`, `refresh_token`, `expires_at`,
  `version`), identity (`user_id`, `name`, `email` of the platform account), `connected`,
  `connected_at/by`. Replaces the single-row `acc_credentials` / `acc_identity`.
- `project_members` — `project_id`, `user_key` (lower-cased NYA email), `entra_oid` (filled at
  first sign-in), `display_name`, `role` (`pm` | `staff`), `added_at/by`.
- `audit_log` — `at`, `by`, `project_id`, `action` (member_added / role_changed /
  member_removed / connected / disconnected / project_created / project_updated), `detail` jsonb.
- `oauth_states` gains `project_id` (the OAuth callback must know which project it connects).

**Project id migration:** existing rows use the ACC project id as `project_id`. Migration creates
project `ucsf-hdh` and rewrites `project_id` in existing tables from the ACC id to `ucsf-hdh`
in one transaction; `connector_settings.project_id` keeps the ACC id. (Builder may instead keep
the ACC id as the internal id for UCSF if the rewrite proves risky — the internal id is opaque.)

## Backend

- **Project context per request:** API paths become `/api/projects/{project_id}/…` (views,
  lookups, decisions, config, flags, files, sync status, connection). A dependency loads the
  project and checks the user's access (403 if not allowed, 404 if the project doesn't exist).
  `/api/projects` lists the projects the user can see with their role.
- **Per-project services:** `ViewService`, `RefreshCoordinator` and the ACC client are created
  per project (lazily, cached in a registry keyed by project id) instead of once in `_wire()`.
  The ACC client reads/writes tokens through `project_connections`.
- **Scheduler:** one scheduler loops over `active` projects with a working connection,
  staggered; each project keeps its own sync state, lock and failure counters. A failing
  project is backed off and reported on `/api/health` per project; others continue.
- **Connect flow:** Admin clicks Connect on a project → `/api/projects/{id}/connection/login`
  → Autodesk sign-in (owner-provided account; Admin types it into Autodesk's page, never ours)
  → callback stores tokens + identity on that project. Then "Pick project": list hubs/projects
  that account can see (`/project/v1/hubs`, `/hubs/{id}/projects`); Admin picks one; saved in
  `connector_settings`. If the API call is refused, the page explains the Custom Integrations
  step.
- **Old routes** (`/api/views/…` etc.) keep working during the transition by resolving to the
  UCSF project, removed once the frontend is switched.
- `ACC_PROJECT_ID` is used once, by the migration, then ignored.

## Frontend

- Header **project switcher** (only visible projects; remembers last choice in localStorage;
  URL carries the project id so links are shareable).
- Every API call goes through the selected project.
- **Project setup page** (`/projects/{id}/setup`, Admin; PMs/Principals see the People section
  of their projects):
  1. Details — name, status.
  2. Connection — connected account name, status, Connect / Reconnect / Disconnect, last sync,
     the Custom Integrations reminder.
  3. Platform project — picker after connecting.
  4. People — list (name, email, role, added by/when); add by NYA email + role; change role;
     remove. Pending members (not yet signed in) shown as "Invited".
  5. Placeholders for pieces 2–4 with "Not set up yet".
- **New project** button (Admin) on the project list.
- Project-less users see the "not on any projects" page.

## UCSF move-over (zero downtime)

1. Deploy migration: create `ucsf-hdh`, move connection rows into `project_connections`, rewrite
   `project_id`, status `active`.
2. UCSF members: v1 has no per-user identity and v2 is not deployed, so nobody can be seeded
   automatically. The user adds UCSF people (PM/Staff) on the setup page before cutover;
   Admins/Principals come from settings.
3. Old routes alias to UCSF until the new frontend ships; then removed.
4. v1 untouched.

## Security

- Tokens encrypted at rest in Postgres? Current single-project tokens are stored plain in a
  private Azure Postgres with Entra-only access. **Builder decision recorded below.**
- Every project-scoped endpoint checks membership server-side; ids are not secrets.
- Audit every role/connection change.

## Answers after the builder check

- **Order:** multi-project is built **before** v2 is deployed to Azure (v2 not live; v1 stays
  live). The migration therefore runs once, in a single step, before anyone depends on v2.
- **Sync before setup is finished (my call):** a project syncs once it is connected and its
  platform project is picked (status `setup` or `active`), so piece 2 can discover fields. Its
  scope until piece 3 = "open and assigned to the connected account", stored per project
  (`projects.scope` jsonb, default `{"kind": "assigned_to_connection", "statuses": OPEN}`) —
  the code reads it from the project, not a constant.
- **Identity matching (my call):** firm lists and members match on any of the Entra `email`,
  `preferred_username`, `upn` claims (lower-cased). `entra_oid` is recorded at first match and
  used from then on.
- **Re-pointing (my call):** once a project has synced RFIs its platform project is locked.
  Reconnecting with a different platform account on the same platform project is allowed with a
  warning ("scope 'assigned to connected account' will change"). A different platform project
  = a new project.

## Decided by the user

- NYA-internal; any NYA account may sign in; roles all in the app (C), firm-wide lists supplied
  by the user in settings, project roles managed in UI.
- Principal = PM rights on own projects + read-only view/export of all projects.
- Per-project platform logins (owner-provided).
- Setup is admin-only and hands-on until after launch.

## My calls (correct me)

- Internal project id separate from the platform id; UCSF = `ucsf-hdh`.
- Project-scoped URLs `/api/projects/{id}/…`; old routes alias to UCSF during transition.
- A new project shows "Setup incomplete" until pieces 2–3 give it scope and base filters.
- One scheduler across projects, staggered, per-project back-off.

## Left to the builder

- Token encryption at rest (recommend: encrypt with a key from Azure Key Vault / app setting;
  acceptable to defer if Postgres access stays Entra-only — record the choice).
- Registry eviction, stagger interval, exact back-off.
- Component split and styling of the setup page.
