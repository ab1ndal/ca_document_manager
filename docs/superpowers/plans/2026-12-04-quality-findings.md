# Quality pass 2026-12-04: raw findings log (chief-of-staff working file)

Assessors (read-only, v2 @ 934c997): latency, low-level design, high-level design, UI/UX,
reliability+security, tests, operations+cost, functional correctness, ACC compatibility,
data protection+DR, DX/tooling/supply chain. Synthesis and plan: `2026-12-04-quality-pass.md`.

## H: high-level design (done)
- H1 new projects default to `legacy` mode (db.py:371) -> create in `conditions` mode. S, needs spec (setup page view creation). USER.
- H2 three mode axes (conditions legacy/shadow, FIELD_CATALOG_SOURCE legacy, highlight legacy+shadow) -> retire legacy per axis (catalog first) after H1 + data check. M each. USER.
- H3 domain rules in store.py:246-305 (view_group, enters_with_nya, detail_stale_after, is_ignored, number match) -> move to backend/rfi_rules.py, re-export. S, AUTO (hot store.py, alone).
- H4 app.py:173-770 runtime classes (RefreshCoordinator, Scheduler, DbState, PrewarmOnWrite, CompressResponses) -> backend/runtime.py + scheduler.py with re-exports; env reads outside Settings (SYNC_EVERY_SECONDS app.py:927, FIELD_CATALOG_SOURCE catalog.py:308, VIEW_PREWARM projects.py:49, APP_VERSION) -> via Settings. S, AUTO.
- H5 Submittals hard-wired out: when it comes, parallel tables + sync_submittals.py; first extract doc-type-neutral sync parts (lock/fence, generation, ACC paging helper, history-attempt scheduling). L. LATER.
- H6 2 instances: scheduler per instance, ACC_SEMAPHORE/MAX_CONCURRENT_SYNCS per process, caches per instance -> scheduler leader via pg_try_advisory_lock; state single-instance invariant; scale up before out. S-M. USER/infra.
- H7 no down migrations, CI runs fakes only; add CI lint failing on DROP/RENAME/NOT NULL without default in new migrations; document expand-then-contract. S, AUTO (lint test).
- H8 MainPage.jsx 1,108 lines / 25 useState; split group/notice container vs grid as touched; TanStack Query only with Submittals. M. LATER.
- H9 prototype files in backend/ -> prototypes/. USER (open TODO).
- Do not: generic item abstraction / rename rfi_* before Submittals; Redis; Store split in parallel with other hot work; delete legacy while any row legacy/shadow; global frontend store; touch migrations 1-16.

## P: data protection + DR (done)
Good: backups/ gitignored + untracked; sslmode require; Fernet tokens + reseal; MSAL sessionStorage; sign-out clears caches; destructive CLIs dry-run/--confirm; migrations append-only.
- P1 HIGH prod dumps (6 x pg_dump, 118 MB, personal data + sealed tokens) + `.env.bak-20261201` (APS secret) + Excel log on laptop next to live `.env` with TOKEN_ENC_KEYS (key + ciphertext together). -> encrypted Azure Storage / BitLocker non-synced folder, delete old dumps + .env.bak, retention line in runbook. USER (deletes user files).
- P2 HIGH no DR doc / drill: PITR retention, geo-backup, restore runbook (PITR -> new server, pg_restore scratch, snapshot compare), run once. Runbook draft AUTO; Azure check + drill USER.
- P3 MED decisions keep only last decided_by/at (upsert), not in audit_log -> audit row `decision_set` old->new in same tx (or decision_history table). S, AUTO, hot pg_store alone.
- P4 MED exports/downloads not audited -> audit attachments_downloaded server-side; POST audit/export from ExportButton. S, AUTO.
- P5 MED audit_log mutable by app role, no retention -> revoke UPDATE/DELETE (prod grant). USER.
- P6 MED no personal-data inventory/retention doc -> docs/privacy.md. S, AUTO (docs).
- P7 LOW-MED browser caches keyed by project not user (shared PC) -> user oid in key prefix, purge others at sign-in. S, AUTO.
- P8 LOW no FKs on older tables -> NOT VALID FKs then VALIDATE (new migration). S-M, AUTO (hot db.py alone). Low value: projects never deleted.
- P9 LOW dev+prod share DB and key -> separate dev DB. M. USER.

## U: UI/UX (done; impeccable + taste)
- U1 CRITICAL RFITable.jsx:198 `<Badge>` not imported (Badges.jsx exports it; line 5 imports only NewStateBadge) -> ReferenceError for any table with an unnamed field column; no error boundary -> blank app. Fix import + top-level ErrorBoundary w/ Reload + eslint react/jsx-no-undef. S AUTO. CONFIRMED by CoS.
- U2 Toaster.jsx:18 live region unmounted when empty -> first toast not announced; keep mounted. S AUTO.
- U3 MainPage.jsx:682/752/783 fixed h-[calc(100vh-8rem)] breaks when header wraps (admin 1280-1440 px) -> h-screen flex column, flex-1 min-h-0; hide name below xl. M (layout, n).
- U4 no feedback/Undo after Accept/Reject (useView.js:241, ReviewPanel.jsx:138) -> toast + Undo; Toaster action support. M AUTO.
- U5 Full sync one click next to Sync now (SyncStatus.jsx:198) -> confirm + spacing. S AUTO.
- U6 aria-live wraps whole lines incl. buttons (SyncStatus.jsx:185, NoticeLine.jsx:84) -> status text only. S AUTO.
- U7 lib/syncStatus.js describeRefresh fallback shows raw error code -> generic text. S AUTO.
- U8 ExportButton.jsx:166 role=menu without keyboard support -> Radix DropdownMenu or drop roles. S-M AUTO. Product Q: export ignores highlight-chip filter (MainPage.jsx:670 vs 915). USER.
- U9 text-slate-400 meaningful text ~2.6:1 (ProjectSetupPage.jsx:250, setup/FieldsSection.jsx:508, highlights/RuleList.jsx:111, setup/parts.jsx:42, setup/PeopleSection.jsx:414/422) -> slate-500/600. S AUTO.
- U10 "Configure Table" gear next to "Project setup" gear, Title Case -> "Table columns", columns icon, sentence case. S AUTO.
- U11 Mark all seen no undo (MainPage.jsx:900) -> toast + Undo, server keeps previous cutoff. M (n).
- U12 row tints ~1.05:1 (RFITable.jsx:19-23) -> stronger tint / left border. S visual (n).
- U13 collapsed filter sidebar blank strip (MainPage.jsx:841) -> vertical label + active count. S (n).
- U14 decorative icons not aria-hidden (ReviewPanel.jsx:46/60/139/142). S AUTO.

## D: low-level design (done)
- D1 import cycle app.py <-> app_conditions/app_highlights/projects (private _iso), 12 E402 imports -> backend/api_deps.py + app_fields.py. M AUTO (import-only).
- D2 backfill_history / backfill_attachments duplicate batch loop; attachments loses counts on exception -> _batched_backfill. M, behavior y (n).
- D3 `(str(e) or type(e).__name__)[:200]` x12 -> error_text(e); positional max_attempts 3 -> DEFAULT_MAX_ATTEMPTS. S AUTO.
- D4 7 hand-rolled LRUs in views.py -> view_caches.py + _BoundedLru (evict/touch only). M concurrency (n).
- D5 sync.py:1284 _with_nya_now swallows involved_fn exception -> warn once per run. S AUTO.
- D6 MainPage stale-reply handling 3 ways -> useLatestRequest hook. M (n).
- D7 MainPage.jsx:373 page background side effect in INC-config effect -> own mount effect + token. S AUTO.
- D8 conditions/engine.py:107-178 implicit fall-through ops -> explicit elif + raise. S AUTO.
- D9 fields.load_field_list lru_cache returns mutable dict -> MappingProxyType / deep copy. S AUTO.
- D10 dup _utcnow (low value).

## T: tests (done) fast suite 47 s (doc says 30), vitest 555 / 5 s
- T1 test_app.py:1840 time.sleep(0.2) waiter race -> Event/poll with deadline. Likely the unexplained flake. S AUTO.
- T2 test_views_prewarm.py:115/444/448 real-time debounce -> inject monotonic or mark timing. S-M AUTO.
- T3 no pytest-timeout -> timeout=60 thread method. S AUTO.
- T4 views.py process caches cleared in 3 files only -> autouse conftest fixture. S AUTO.
- T5 role x route matrix missing -> PROTECTED entries declare action; loop roles vs access.allowed. M AUTO.
- T6 test_views_groups_perf.py:62 6500-row setup per test (14.5 s x2) -> small fixture for non-timing tests. S AUTO.
- T7 test_conditions_legacy.py:121 24 s single test -> parametrize per INC; test_app.py:264 11 s per route. S AUTO.
- T8 rfi_versions / rfi_rows_versioned no contract tests. S, PG run by CoS.
- T9 useView.js etc. untested -> jsdom + @testing-library/react per-file env; renderHook cases. M AUTO.
- T10 make_env dup x3, env fixtures dup -> tests/fixtures.py (hot test_sync.py). S.
- T11 test_views_conditions.py:610 sleep proves nothing -> signal. S AUTO.
- T12 cache._loading internal asserted (test_views_conditions.py:625). S low.

## L: latency (done) build: one 1,834 KB main chunk (529 KB gz)
- (U1 again: Badge import, came in with a3ebdcf)
- L1 orjson for json_response (app.py:842) + app_conditions._json (:97): stdlib dumps 123 ms local for 7 MB view payload, paid per request (newState after cache). + new dep, equality test. S AUTO.
- L2 vite manualChunks (ag-grid, msal, react, radix) + React.lazy MainPage/ProjectSetupPage. S AUTO.
- L3 AG Grid AllCommunityModule -> ~10 needed modules. S/M, silent breakage risk (n; needs browser check).
- L4 cold first view after deploy (prewarmer recent list in memory) -> warm default groups at startup or persist recent keys; WEBSITE_WARMUP_PATH. M, memory risk (n).
- L5 ETag/304 for view rows. M (n).
- L6 MainPage.jsx:343 setLookups new object each open -> colDefs rebuild + refreshCells(force). Compare before set. S AUTO.
- L7 detail panel prefetch prev/next. M AUTO.
- L8 /lookups, /views list, rfi_detail bypass json_response (126 ms / 1,000 rows default encoder). S AUTO.

## X: DX / static analysis / supply chain (done; uvx ruff + pip-audit, npm audit/outdated)
- X1 30 Python CVE advisories: starlette 0.50 (10, pinned by fastapi <0.129), urllib3 2.5 (10), requests, anyio, certifi, idna, dotenv. poetry update small libs (S); fastapi/starlette bump (M, full suite). n (changes deploy) -> USER-lite.
- X2 no ruff/mypy/pre-commit; ruff 430 issues, real F-class: fields.py:266 unused buf, import_acc_export.py:97 `value != value`, pg_store.py:34 unused import, 6 in tests; 58 unused noqa. -> [tool.ruff] select F,E9,B,I,UP + dev dep + pre-commit; fix F now, format later in one commit. S AUTO (not CI gate).
- X3 CI only on push to v2 (= deploy), serial pytest -> ci.yml on pull_request + non-v2 pushes, -n auto. S AUTO (new non-deploying workflow).
- X4 npm audit prod: 5 vulns (3 high) via exceljs 4.4.0 (tmp, uuid, minimatch, brace-expansion); 26 outdated (ag-grid 34->36, vite 7->8...). npm audit fix (no --force). n (bundle) -> USER-lite.
- X5 python 3.11 local vs 3.12 CI/App Service; README Node 18+ but Vite 7 needs >=20.19 -> .python-version 3.12, .nvmrc 22, engines. XS AUTO.
- X6 README stale (Autodesk login page; .env sample lacks TOKEN_ENC_KEYS/PG_*); CLAUDE.md dense -> README quick-start + docs/cli.md. S AUTO.
- X7 tracked .DS_Store x2, empty config.yaml; .gitignore lacks .DS_Store, .superpowers/, aps_token.json -> git rm --cached + ignore. XS AUTO.
- X8 Actions pinned by tag with id-token: write -> SHA pins + Dependabot. S n (CI).
- X9 prototype poetry group only for untracked prototype; vitest --passWithNoTests hides empty suite. XS AUTO.

## C: ACC compatibility (done; APS docs)
- C1 HIGH same ACC login connected to 2 projects: APS keeps one refresh token per user/app -> B's connect kills A's token -> A auto-disconnects (pg_store.refresh_locked). Spec assumes distinct logins, code doesn't check. -> refuse/warn on duplicate ACC user id at verify; long-term shared token per account. USER (product).
- C2 MED-HIGH 429 Retry-After capped 8 s (MAX_DELAY), no process-wide pause -> honor up to ~60 s + global "pause until" in _send; count 429s. S AUTO.
- C3 MED rfis/{id}/activities undocumented; history.py:141 skips unparseable entries silently -> shape check, count unparseable, loud warning/health signal per batch; note in memory. S-M AUTO.
- C4 MED page caps silently truncate (activities 20x50, comments, attachments/folders 10 pages); no sort on activities -> flag + warn when more pages remain; explicit sort if accepted. S AUTO.
- C5 MED lost refresh response (token rotated, reply lost) -> disconnect. -> audit "refresh response lost", shorter token read timeout, notify Admins. Logging part S AUTO. (CoS note: same as earlier Codex note, pre-existing.)
- C6 LOW account:read scope unused -> drop after live check. XS USER.
- C7 LOW region stored, unused (US endpoints only) -> refuse non-US hubs or send region header. S USER.
- C8 LOW APS developer-hub enrolment (2025-26 business model) -> confirm in runbook. USER.
- C9 LOW Tailwind v4 needs Safari 16.4+/Chrome 111+ -> state supported browsers + browserslist. XS AUTO.

## R: reliability + security (done) nothing critical/high; authz, IDOR, OAuth, secrets, CSP, Excel formula injection all OK
- R1 MED conditions/tags.py:165 _find lru_cache(50k) keyed by full long texts (question bodies) -> 10s-100s MB -> only cache when len <= NORMALIZE_CACHE_MAX_LEN. S AUTO.
- R2 MED import_acc_export.py:116 reads whole XLSX into lists (10 MB zipped -> millions of cells -> OOM) -> row/cell caps, 413. S AUTO.
- R3 MED no process-wide cap on zip/file downloads (~56 MB RAM each) -> BoundedSemaphore(2) non-blocking, 503 busy + Retry-After. S AUTO.
- R4 LOW obs._routes keyed by raw method (h11 accepts any token) -> unbounded -> non-standard methods as OTHER. XS AUTO.
- R5 LOW auth.py JWKS fetch failure -> 401 (users look signed out) + 30 s timeout under lock -> ServiceUnavailable 503, timeout=5. S AUTO.
- R6 LOW POST /sync incremental needs only view, no cooldown -> debounce for callers without connect. S AUTO.
- R7 LOW increments save = set_config + _mirror_into_views separate tx; mirror failure only logged -> warning in response. n.
- Note: defusedxml not installed (openpyxl XML entity expansion; PM-only upload). XS AUTO (add dep).

## O: operations + cost (done; az read-only) solid: OIDC, tests before deploy, deploy waits for version, Always On, KV refs, SWA CSP/HSTS, PG 7-day backups
- O1 health 200 with db:false; deploy loop checks version only; web test matches stale:false only -> DB outage never alerts, failed-migration deploy goes green. -> deploy loop require "db":true (AUTO); web test match db:true + log alert for lastError (USER, Azure).
- O2 every deploy restarts the only instance (B1 no slots), cold caches, no rollback doc -> runbook rollback (redeploy earlier api.zip; expand-only migrations) + workflow_dispatch redeploy SHA (AUTO); P0v3 + staging slot later (~+$50/mo, USER).
- O3 memory peak 86% / CPU 95% last hour, no memory/CPU/5xx alerts -> B2 (+~$13/mo) + metric alerts (USER).
- O4 logs filesystem 3 days/100 MB, no diagnostic setting; LA daily cap unlimited -> diagnostic setting to projectfinder-logs, cap 0.2 GB/day, query alerts (~$0-3/mo, USER).
- O5 Standard availability test 4 locations x 5 min ~35k runs/mo, maybe ~$40/mo (unverified price) -> check bill; 2 locations (USER).
- O6 CI pytest serial incl. flaky timing tests; no PG/migration test before prod -> -n auto (excl timing) + nightly/manual postgres:18 service job off deploy path. S AUTO.
- O7 no restore drill; geo-backup off; storage auto-grow off at 32 GB (shared server); DB alerts notify only codesearch-alerts -> restore runbook (AUTO), drill + auto-grow + alert group (USER).
- O8 TOKEN_ENC_KEYS rotation not in deploy doc (KV ref refresh up to 24 h -> restart) -> doc section (AUTO); purge protection (irreversible, USER).
- O9 no branch protection on v2; actions tag-pinned; ENABLE_ORYX_BUILD unneeded. doc/pin AUTO-ish (CI pin = n per X8).

## F: functional correctness (done; probes outside repo) mismatch rule, groups, NYA mark, dates, exports, attachments, name clashes all correct
- F1 HIGH engine.py:110 unknown field -> every condition false incl. has_tag none / is_empty; legacy_base_filter uses hardcoded INCREMENT_ATTR; project without (discovered) Increment field -> all INC mentions land in Needs review. UCSF unaffected (field known). -> unknown field: has_tag none + is_empty True, rest false; contract test. S AUTO.
- F2 MED plural/spelled tags not found ("INCs 3 and 4", "Increments 3 & 4", "INC 1 - 3", "INC2-INC4", "INC 2 thru 4"). Signatures change -> decisions stale. USER.
- F3 MED inc3_log.py:16-17 hardcoded TRADE_PARTNER_ATTR / CCD_NUMBER_ATTR -> blank silently in other projects -> lookup by catalog name + warn. USER (which names).
- F4 LOW legacy TYPE_RE stricter than conditions ("INC 2-4 Structural"). USER (legacy frozen).
- F5 LOW inc3_log Returned < Rec'd possible (answeredAt fallback) -> only when >= received. USER.
- F6 LOW stale Reject returns to Needs review when signals change. USER (spec reading).
- F7 LOW CLAUDE.md ignored list lacks draft. AUTO docs.
