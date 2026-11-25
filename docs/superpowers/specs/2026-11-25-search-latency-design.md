# Search Latency — Design

_Date: 2026-11-25 · Status: draft, awaiting approval_

## Intent

Users open the app to see which RFIs are new or pending, then copy the list elsewhere. Slow searches hurt adoption. They also feed the trust problem: users are unsure the list is complete. Goal: a typical search comes back in about 1–3 s instead of tens of seconds, without making the list less complete. Where possible it should become more complete.

## Goals

- Cut `POST /api/rfis` latency, mainly by removing the per-RFI detail call.
- Measure it: log timings per phase so we can show a before/after number.
- Never return fewer RFIs than ACC has because of our own code (no 200 cap, no silent drops).

## Non-goals

- Caching or background sync (rejected: stale data works against trust).
- Per-user logins: a Microsoft (Entra ID) login is planned for later; the firm keeps a single ACC login.
- UI redesign (separate `docs/ui-ux-review.md` work).

## Anti-goals

- Faster but quietly incomplete. If anything is partial, the user must be told.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (picked)** | Get the data from search; fetch details only for responses, in parallel | Biggest win (1–2 API calls typical). Touches search and route code. |
| B | Keep the per-RFI calls, run them in parallel | Smaller change, ~5–10×. Still N calls, still exposed to rate limits. |
| C | Cache in Redis, refresh in background | Near-instant, but stale data hurts trust. Revisit later. |

User picked A.

## Design

### Live API findings (2026-11-25)

Read-only probes ran against the live project, using the app's own search filter (open statuses, assigned to the logged-in user): 66 RFIs. The ACC docs are **wrong or incomplete** on several points. These findings come from the live API, not the docs.

| Finding | Evidence |
|---|---|
| Default search (no `fields`) leaves out `customAttributes`, `previousStatus`, `openedAt`, `workflowType`, `managerType`, `constructionManagerType`, `syncVersion`, `draftResponses` | Key diff of search vs. detail, 5 RFIs |
| An explicit `fields` list can return `customAttributes`, `previousStatus`, `openedAt` | Search with `fields` → 200 |
| An explicit `fields` list **rejects** `responses`, `draftResponses`, `workflowType`, `virtualFolderUrn`, `permittedActions`, `hash`, `maxAssignees`, `platform`, and also drops other default fields | 400 `ENUM_MISMATCH`; key diff |
| Default search **does** include `responses`. The only difference from detail is `isEditable` (null in search) | Response-level diff, 3 RFIs with responses |
| **Default search + explicit search `["id","customAttributes","previousStatus","openedAt"]`, merged by `id`, matches detail on all 31 app fields for all 66 RFIs** | Field-by-field diff, 0 mismatches |
| `draftResponses` is available only from detail. It was empty on all 66 RFIs | Detail scan |
| Max page `limit` = 200 (201 → 400 `MAXIMUM`) | Direct test |
| Timings: search ≈ 0.8–1.1 s; detail ≈ 1.3 s per call. 66 detail calls take ≈ 88 s one by one, ≈ 12 s with 8 in parallel. The two merged searches run in parallel ≈ 1.5 s | Timed probes |
| **Refresh race reproduced:** two parallel calls on an expired token both refreshed; the second got 400 from `/authentication/v2/token` | Live crash in probe |

### Follow-up research (2026-11-25)

| Topic | Finding | Effect on the plan |
|---|---|---|
| Paging | Unfiltered project = 6,453 RFIs. Four pages of 200 sorted `createdAt ASC`: 0 duplicates, 0 `createdAt` ties, and the two search variants returned identical IDs in identical order on every page | Offset paging is safe; merging the pair page by page is safe |
| Filters + merge | With search text `INC3`, an `updatedAt` filter or a `createdAt` filter, both variants return identical ID sets | Merged pair is valid for every increment |
| **Search text** | ACC `search` is plain keyword matching. Case-insensitive (`inc3` = `INC3` = 51). **No OR, no quotes**: `"INC 3" OR "INC3"`, `"INC3"`, `INC3 OR INC 3` all return **0**. `INC3` (51) and `INC 3` (2) don't overlap | **Live bug:** the saved "Custom Search" term returns nothing. Fix in scope (step 1b) |
| Search latency | 5 identical 200-row searches: median 1.34 s (1.16–1.73 s) | Expected total ≈ 1.5–2 s with all calls parallel |
| Rate limits | No RFI-specific limit in the APS docs; other ACC services ≈ 300/min with HTTP 429. Search responses carry **no** rate-limit or `Retry-After` headers | Retry 429/5xx with exponential backoff (honour `Retry-After` if it ever appears); cap concurrent ACC calls at 8 per request |
| Tokens | Access token 60 min; refresh token 15 days, and **a new refresh token is issued on every refresh** (the old one dies). Race reproduced live | Refresh lock (step 5). On refresh failure (e.g. 15 days unused): clear tokens and return 401 so the frontend shows login, not a 500 |
| Saved configs | `responses` is on in INC 2 and Custom Search; `draftResponses` is on in **no** increment | Detail calls won't run in normal use today |
| Serving | Three entry points: `backend.main` (`run(app)`), `app_launcher.py` (pywebview desktop, `bottle_run`), `wsgi.py` (WSGI host). Bottle 0.13.4's `WaitressServer` forwards extra options to `waitress.serve` | Use `server="waitress", threads=8` in both `run` calls; `wsgi.py` is unchanged |

Sources: APS OAuth field guide (token lifetimes and rotation), APS ACC rate-limit pages, and the RFI `search:rfis` and `GET rfis/:id` reference. The rest comes from live probes.

### Plan

1b. **Generous increment classification, done in the app.** _(Replaces the earlier idea of splitting OR terms. Background: the [data-quality report](https://claude.ai/artifact/Xu9nLUSwzvNgmC1EuNSHVr).)_ We don't control data entry in ACC, so the app must tolerate it:
   - Fetch every candidate RFI for the status/assignee/date filters **without** ACC keyword search (≈ 66 rows, one page). Classify locally.
   - An RFI belongs to INC N if **any** signal says so:
     - its RFI type name contains INC N (normalise case and whitespace, so the three INC 4 types and "INC 2 - Structural RFI " all count);
     - its Increment dropdown includes INC N;
     - its title or question has a loose tag: optional leading I, N/M, C/K, then optional spaces or punctuation, then the digit (`INC3`, `INC 3`, `inc-3`, `NC3`, `IMC3`).
   - Tag pattern, tested against every spelling a user reported and a scan of all 6,454 titles:
     - matches `INC3`, `INC 3`, `NC3`, `NC 3`, `LNC3`, `LNC 3`, `lNC3`, `lNC 3`, `ICN3`;
     - expands multi-increment tags: `INC2/3` → 2, 3; `INC2/INC3`, `INC2&3`, `INC2/3/4`;
     - does not match `Seq 13`, `RFI 004`, `since 3` or `concrete 3`.
   - An RFI can belong to several increments; it shows under each.
   - **Confidence tiers** (per increment N):

     | Tier | Rule |
     |---|---|
     | High → Included | Type names INC N and no other signal names a different increment; **or** no INC type, but the dropdown and a clean `INC N` tag agree |
     | Needs review | Type names INC N but the dropdown or a clean tag disagrees; type names another increment; dropdown only; clean tag only; typo-only match |
     | Not shown | No signal mentions INC N |

     Live result for INC 3: **open RFIs (any assignee): 55 high, 7 review.** All statuses: 4,124 high, 122 review.
   - **Reviewer flow:**
     - Review rows sit in a "Needs review" section with the reason (e.g. "type = INC 2; title also mentions INC3") and Accept/Reject buttons.
     - Accept moves the row into Included, marked "accepted". Reject moves it to a collapsed Rejected list, with undo.
     - The table and the Excel export contain Included only.
     - Decisions are saved and shared (Redis via `token_store`), keyed by increment + RFI id, holding `decision`, `decidedAt`, `decidedBy` (null until Microsoft login) and a signature of the signals at decision time. A rejected RFI whose signature changes goes back to Needs review.
   - Excel export: "Included" sheet + "Needs review" sheet with reasons.
   - Every row gets a "Matched by" value (type / dropdown / text + the matched spelling).
   - _No AI classifier for now:_ the pattern catches every reported typo deterministically, and the review bucket is small (7 open). An AI pass could later pre-sort the review bucket if it grows.
   - Free-text search, if the user types any, is also applied locally (case-insensitive substring over title, question and custom ID), so `OR` and quotes can't silently zero the list.
   - Verify against live data: all 52 open NYA RFIs typed "INC 3 - Structural RFI" must appear in INC 3, including 05887 (`NC3`) and 05891 (`INC 3`).

1. **Two searches per page, merged.** For each page, run in parallel: (a) the default search with no `fields`, and (b) the same filter with `fields: ["id","customAttributes","previousStatus","openedAt"]`. Merge (b) into (a) by `id`. `search_rfis()` returns RFI objects, not IDs.
2. **Pagination.** Loop on `offset` in pages of 200 (the API max) until `totalResults` is reached. Safety cap at 2,000 rows, with a warning if hit. The frontend `limit` stops acting as a hard cap.
3. **Date filter.** Run the `createdAt` and `updatedAt` searches concurrently (each is the merged pair from step 1) and merge them by `id`.
4. **Details only for `draftResponses`.** Only if the requested fields include `draftResponses`, fetch `GET rfis/:id` for those rows, 8 in parallel (≈ 12 s for 66). Otherwise make no detail calls. `responses` comes from search.
5. **HTTP layer (`Client`).**
   - One shared `requests.Session` for connection reuse.
   - Retry on 429/5xx with backoff, honouring `Retry-After`; max 3 attempts.
   - A lock around token refresh, so parallel 401s don't each refresh and burn the rotating refresh token. A thread that waited reuses the new token.
6. **No silent drops.**
   - If a detail fetch fails, keep the row with its search data, leave the responses fields empty, and add a warning.
   - If a custom-attribute option is not in `fieldList.json`, show the raw value instead of raising KeyError.
   - Response shape becomes `{"items": [...], "total": N, "warnings": [...]}`. The frontend shows a small notice when `warnings` is non-empty.
7. **Server (deferred to the deployment phase).** Run under waitress (already a dependency) with 8 threads instead of Bottle's single-threaded default, in both `backend/main.py` and `app_launcher.py`.
7b. **Expired login.** If a token refresh fails, clear the stored tokens and return 401, so the frontend's existing `onAuthFailure` shows the login page.
8. **Small fixes on the same path.**
   - Load `fieldList.json` once at startup.
   - Define `logger` in `main.py`.
   - Handle `fields` = None in the route.
9. **Timing logs.** Log the duration of the search phase, the detail phase and the total, plus row count, for each request.

## Constraints

- `Client` is a single shared instance. Session is always `"global"` today, so sharing it across waitress threads is acceptable for now. Per-user sessions are out of scope.
- Status filter stays `open/openRev1/openRev2`; the `assignedTo` filter is unchanged.

## Decisions (answered 2026-11-25)

| # | Question | Decision |
|---|---|---|
| 1 | Accept/Reject decisions: shared or per session? | **Saved and shared** for the team, in Redis via `token_store` |
| 2 | Which RFIs are candidates? | **NYA-assigned only** (today's `assignedTo` filter) |
| 3 | Which statuses count as pending? | **open, openRev1, openRev2** (unchanged) |
| 4 | The "~40" INC 3 Structural RFIs vs. ACC's 52 (NYA) | **A rough estimate**; nothing to reconcile |
| 5 | Increment views | **As proposed:** the view name picks the increment, the saved search text is an optional extra filter, Custom Search = free text matched in the app |
| 6 | A rejected RFI whose signals later change | **Comes back to Needs review.** Store a signature of the signals with each decision |
| 7 | Excel export | **Included sheet + "Needs review" sheet** (unreviewed RFIs with their reason) |
| 8 | Who made a decision | Record the **time now**. Keep a nullable `decidedBy` field; a planned **Microsoft (Entra ID) login** for app users will fill it. The firm keeps a single ACC login |
| 10 | What marks an RFI "New" (v2) | **New or changed** since the user last pressed "Mark all seen": entered the pending list (new, reopened, newly assigned) → "New"; changed in ACC → "Updated". Replaces the "Updated After" filter |
| 9 | Draft Responses column | **Keep.** Slow per-RFI calls run only when a view turns it on; show a note that it slows the search |

**Deferred to the deployment phase:** the waitress switch (step 7) and any change to `app_launcher.py` / `wsgi.py`. The likely target is Azure (user, 2026-11-25), so this work adds no new infrastructure. Review decisions go through `token_store`, which uses Redis today; Azure Cache for Redis is a drop-in replacement.

## Rewrite and storage (added 2026-11-25)

The user approved a major rewrite if it makes the app better.

- **Backend → FastAPI.** `fastapi` 0.128.0 is already installed (plus `httpx` and `pydantic` 2.12). Add `uvicorn`.
  - Gains: request validation, a real test client (`TestClient`), explicit 401/502 handling, and `CORSMiddleware` limited to `FRONTEND_URL`, replacing the hand-rolled hook that echoes any origin.
  - Bottle routes are ported 1:1 for the paths the frontend uses: `/api/login`, `/callback`, `/api/logout`, `/api/auth/status`, `/api/rfis`, `/api/rfis/attributes`, `/api/config/increments` (GET/POST), `/api/acc/download-zip`.
  - Plus the new `/api/review`.
  - Dropped: `/api/config/fields` (no frontend caller), `/api/acc/signed-download` (a TODO stub) and `/api/test`.
  - The shared mutable `Client.set_session()` goes away. There is one firm-wide ACC credential, so the `X-Session-Id` header is accepted but ignored.
- **Storage → PostgreSQL** on the existing server **`nya-codesearch-cus`** (resource group `projectfinder`, Central US, PG 18, Burstable B1ms; the user picked it for future consolidation of all three apps). Redis/Upstash is removed.
  - Server facts (read-only check):
    - Entra-only auth (password auth disabled).
    - The user is an Entra admin.
    - A firewall rule `abindal-dev` already exists.
    - The existing per-app database pattern is `codesearch`, `codesearch_dev`, `codesearch_test`.
    - 7-day peaks: CPU 46%, memory 93%, storage 21% of 32 GB (auto-grow off), 20 connections.
  - New databases: `cadocmgr`, `cadocmgr_dev` and `cadocmgr_test`, following the codesearch pattern, each with the app's own Entra role. Creating them is an infra action, done during execution only after user confirmation.
  - Auth: `azure-identity` `DefaultAzureCredential` provides a token for scope `https://ossrdbms-aad.database.windows.net/.default`, used as the password. Locally that is `az login`; in Azure, a managed identity.
  - Tables: `acc_credentials` (one row, the rotating ACC token), `app_config` (project_id + key → JSONB; increment views), `review_decisions` (project_id, increment, rfi_id, decision, signature, decided_at, decided_by).
  - `project_id` (the ACC project UUID) is on every per-project table. The user plans to run the full document flow for new projects inside this app in future, replacing the separate Excel log (not in this round).
  - The token refresh race is solved with `SELECT … FOR UPDATE` on the credential row, which is safe across processes and workers.
  - One-off migration: copy `config:increments` from Upstash into `app_config`. Tokens are not migrated; one re-login is needed.
- **Frontend.** A single `lib/api.js` (base URL via `??`, so an empty `VITE_API_BASE_URL` means same-origin; 401 → login). `MainPage` is split into a `useRfiSearch` hook, `ReviewPanel` and the table. Vitest is added for the pure helpers.
- **Desktop launcher.** `app_launcher.py` switches from `bottle_run` to `uvicorn.run` in its thread so it keeps working. Retiring it is a deployment-phase decision (see `docs/research/2026-11-25-azure-migration.md`).

## Architecture v2: background sync + Microsoft login (added 2026-11-25, supersedes the live-search steps 1–4)

**Why it changed.** The user proposed that the database fetches RFIs in the background and the app only shows views: "we are not refetching information at query time… only do this for new items". With Postgres in place this beats approach A:
- No ACC calls happen at view time.
- One process talks to ACC, so the token race is gone.
- Paging gaps are reconciled.
- It enables "new since last visit" and the future document-flow work.

The staleness concern that rejected approach C is handled by showing "Last synced …" and a **Sync now** button.

**Sync (`python -m backend.sync --mode incremental|full`, host-neutral):**
- **Incremental, every ~5 min:**
  - ACC search with `updatedAt ≥ watermark − 15 min`, all statuses, no assignee filter (new **and** changed RFIs, so answered or closed ones leave the pending list).
  - Then `GET rfis/:id` detail for every changed RFI whose status is open/openRev1/openRev2. The detail is the full record, including `customAttributes` and `draftResponses`, so the two-variant merge is no longer needed for anything shown.
- **Full, nightly:**
  - Page the whole project (~6.5k RFIs, ~33 pages).
  - Verify that the unique count equals `totalResults`; retry up to 3×.
  - Only then mark rows not seen as `deleted_at`.
  - Fetch details for all open RFIs (~70, ~12 s).
- **Single runner:** a Postgres advisory lock. A run that finds the lock held exits ("already running").
- **State:** `sync_state` records last start and finish, watermark, status, error and counts. The UI shows it.
- **Scheduling:** decided in the Azure deployment phase (e.g. Functions timer, Container Apps job or WebJob). Locally the job is run by hand or with `--every 300`.

**Views read Postgres only.**
- `rfis` table: `project_id, id, custom_identifier, status, assigned_ids text[], rfi_type_id, created_at, updated_at, first_seen_at, last_synced_at, deleted_at, has_detail, data jsonb`.
- Candidates are filtered in SQL (open statuses, NYA id in `assigned_ids`, not deleted).
- Classification runs at read time, which is cheap and means a classifier change needs no re-sync.
- **"New":** a row is new for a user if `first_seen_at` > that user's `last_seen_at` for the view. A **Mark all seen** button updates it.

**Microsoft (Entra ID) login, in this round.**
- The React app signs users in with MSAL and calls the API with an Entra access token.
- The backend validates the JWT on every route (issuer/tenant, audience = API app id, signature via JWKS, expiry).
- Access is limited to an assigned group ("Assignment required").
- An app role **Admin** gates connecting or reconnecting the firm's ACC account and logout.
- `decidedBy` = the user's UPN/oid.
- The ACC OAuth `state` is random, single-use, expires after 10 minutes and is bound to the admin who started it.
- Local dev may run `AUTH_MODE=dev` (a fixed fake user), allowed only when `FRONTEND_URL` is localhost.

**Hardening adopted from three reviews** (plan consistency, docs pass, Codex adversarial):
- **Classifier:**
  - Unicode normalisation (dashes, NBSP).
  - One token grammar for clean and loose matching.
  - Bounded `TYPE` parsing, increments limited to 1–6.
  - URL, filename, sheet and date contexts excluded.
  - **Question-body evidence can only ever put an RFI in review, never auto-include it.**
- **Decisions:**
  - Resolved before tiers, so a rejection is not overridden by a later "high".
  - The signature covers the evidence and the classifier version; both accept and reject are checked for staleness.
  - An RFI whose signals vanish after a decision resurfaces as "signals removed".
  - Writes use compare-and-set with a version (409 on conflict), and the server recomputes the signature.
- **Refresh:** only `invalid_grant` clears the credential (committed before raising). Transient errors keep it. HTTP, lock and pool timeouts are set. Callers are collapsed in-process before taking the DB lock.
- **Export:** an "About" sheet records the view, filters, last sync time and warnings.

**Cutover and rollback:**
- The old Render/Vercel/Upstash app stays untouched until the Azure launch; rollback is a URL switch.
- The increment-config import keeps a JSON backup and refuses to overwrite unless forced.
- Timing baselines are taken from the old app before cutover.

**Out of scope (deployment phase):** Azure hosting, scheduling and networking; retiring the desktop exe. With Postgres and Entra login it is no longer supported and its files are left untouched.

## Left to the builder

- Where the thread pool and retry helper live (inside `client.py` is fine).
- Test layout: unit tests with mocked HTTP for pagination, date-merge, flatten fallback, retry, and the refresh lock.
- How the warning notice looks in `MainPage.jsx`: plain and small, near the results count.

## Verify

- Before/after timings from the logs on the same search.
- Row count matches ACC's own RFI list for the same filters, including a filter that returns more than 200 RFIs.
- A regression test with recorded search and detail payloads: the merged search rows equal the detail rows on every `fieldList.json` key except `draftResponses` (the same check the live probe ran).
- Expected: a typical search (66 RFIs, no draft responses) goes from ≈ 90 s to ≈ 1.5 s.
