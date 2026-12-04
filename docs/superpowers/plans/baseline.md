# Preflight baseline (2026-11-25)

## P3b updatedAt behaviour

**Method.** Read-only. Searched `search:rfis` with `filter.updatedAt = "<now-30d>..9999-12-31T23:59:59Z"`, sort `updatedAt DESC`, fields `["id","customIdentifier","previousStatus","openedAt","customAttributes"]`. The window contains 807 RFIs. The first page (200) was taken and detail was fetched (GET) for the 150 most recently updated. Each detail's `updatedAt` was compared with every other `*At` timestamp, and with max `responses[].createdAt` / `responses[].updatedAt`. Nothing was changed in ACC.

Sample caveat: the 150 newest RFIs span only 2026-11-24T19:06Z to 2026-11-25T21:13Z (about 1.1 days), not the full 30 days. Many were bulk/recent activity. Status mix: open 80, closed 42, openRev2 14, submitted 6, openRev1 3, answered 2, answeredRev1 2, answeredManager 1. 50 had responses.

| Timestamp compared | n present | updatedAt >= timestamp |
|---|---|---|
| createdAt | 150 | 150/150 |
| openedAt | 144 | 140/144 |
| answeredAt | 48 | 48/48 |
| respondedAt | 44 | 44/44 |
| closedAt | 43 | 43/43 |
| max responses[].createdAt | 50 | 50/50 |
| max responses[].updatedAt | 50 | 50/50 |

Counter-examples (all `openedAt`): 05911, 05735.1, 05903, 05894. In each, `openedAt` is 3 to 5 ms after `updatedAt` (e.g. 05911 updatedAt 20:34:38.548Z, openedAt 20:34:38.553Z). This is the same transaction with ms-level write ordering, not a missed bump.

Other observations:
- `updatedAt` exactly equals `createdAt` for 5 RFIs (never touched since creation).
- `previousStatus` is populated for 120/150 (submitted 55, answeredManager 34, openRev1 15, open 4, answered 4, draft 4, answeredRev1 2, openRev2 2). Examples where status changed recently and `updatedAt` is current: 05829 (answeredRev1 -> answeredManager), 05313 (answeredManager -> closed), 05600 (open -> answered), 05910 (openRev1 -> openRev2). There is no dedicated `statusChangedAt` field.
- Detail fields available: `updatedBy`, `hash`, `syncVersion`, `commentsCount`, `assignedTo`, `reviewers`, `watchers`, `coReviewers`. No assignment-change timestamp or activity log.

**Conclusion.**
- (a) Response added: consistent with `updatedAt` bumping (50/50 responses have createdAt/updatedAt <= RFI updatedAt).
- (b) Assignees changed: cannot be determined (see unknowns).
- (c) Status changed: consistent with bumping (answered/responded/closed timestamps all <= updatedAt; recent `previousStatus` transitions carry current updatedAt).
- Note: `updatedAt >= timestamp` is necessary but not sufficient proof that the event caused the bump; it is what a bumping field would show, and no counter-example beyond ms-level ordering was found.

**Unknowns.**
- Assignee changes: no assignment timestamp or history is exposed, and we cannot change data, so whether reassigning bumps `updatedAt` is untested. `assignedTo` only shows current state.
- Sample covers about 1 day of the 30-day window, so older behaviour is unsampled.
- `commentsCount` changes: no comment timestamps available; untested.
- Direct causation (event then bump) requires a controlled write, not possible read-only.
- Recommendation for sync design: do not rely on `updatedAt` alone for assignee changes; pair with periodic full reconciliation of `assignedTo`.

## P5 v1 timings

**Request.** `POST http://localhost:8000/api/rfis`, header `X-Session-Id: global`, body = MainPage defaults plus saved config from Redis `config:increments`: `{"searchText": <searchTerm>, "updatedAfter": "", "assignee": "NYA Team", "limit": 200, "increment": <name>, "fields": [enabled keys sorted by order]}`.
- INC 3: searchText `INC3`; 8 fields (customIdentifier, title, question, status, createdAt, dueDate, ba7a05f1-..., 20860698-...).
- Custom Search: searchText `"INC 3" OR  "INC3"`; 10 fields (adds responses, virtualFolderUrn).
- Server: `poetry run python -m backend.main`, started fresh, runs strictly sequential, then stopped.

| View | Run | Seconds | Rows |
|---|---|---|---|
| INC 3 | 1 | 49.6 | 49 |
| INC 3 | 2 | 43.2 | 49 |
| INC 3 | 3 | 43.9 | 49 |
| Custom Search | 1 | 3.0 | 0 |
| Custom Search | 2 | 3.0 | 0 |
| Custom Search | 3 | 3.0 | 0 |

**Median:** INC 3 = 43.9 s (49 rows, about 0.9 s per row from N+1 detail GETs); Custom Search = 3.0 s (0 rows).

Note: Custom Search returned 0 rows with the saved term `"INC 3" OR  "INC3"` (HTTP 200), so its timing reflects search only, not detail fetching, and is not representative of a populated Custom Search. INC 3 is the meaningful latency baseline.
