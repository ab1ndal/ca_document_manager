# ACC Sheets download: where it stands (2026-12-30)

**Status: blocked, cause not proven. No product code changed.**

This repo is public: account, project, sheet, client and request IDs are kept out. They are in the
private folder `acc-sheets-private` handed over outside git.

## Goal

A response sometimes needs the drawing sheet attached. The app (or a CLI) should download the
**current** published sheet from ACC Sheets by sheet number, with every markup option off. A stored
older copy is not acceptable. A ProcessCentral session asked for this; its design is in that repo,
`docs/superpowers/specs/2026-12-29-acc-sheet-download-design.md` (phase 1: a `sheets` CLI here).

## Results (read-only checks and one export attempt, project-member shared account)

| Call | 3-legged | App-only (2-legged) |
|---|---|---|
| Sheets: list, version sets, collections, batch-get | 403 `api access deny` | 403 `api access deny` |
| Sheets: export (`data:write`) and export status | 401 `API access denied.` | not tried |
| RFIs, Submittals, Issues, Forms, Assets, Photos, Locations | 200 | refused or no user accepted |
| Data Management folder details and contents | 200 | 403 |
| `GET project/v1/hubs` | 200, no hubs, `BIM360DM_ERROR` warnings | 200, no hubs |

The same account opens and downloads the sheets in the browser. Reviews and Transmittals were also
refused; they are not needed, and their paths were never checked against the docs.

## What that does and does not show

- Ruled out: token scope (`data:write` did not help), project id format, token type, project
  membership, browser-level sheet access.
- Leading explanation, **not proven**: the app is not added (or not active) under Custom
  Integrations on the account owner's ACC account. Not explained: why some APIs work with a user
  sign-in anyway.
- A missing Build subscription is less likely (Forms and Photos work with the same token) but not
  ruled out. Autodesk's note about it covers Secure Service Accounts:
  <https://aps.autodesk.com/en/docs/ssa/v1/developers_guide/known-issues>.

## Next, in order

The account owner is a different company: go to them once, with a specific ask.

1. Check whether the owner ever confirmed adding the app.
2. Send the drafted Autodesk support question (private folder).
3. Test on a hub we administer: our own if one exists, else a 30-day Forma Build trial (not
   confirmed that a trial grants Account Admin). Add the Client ID only, upload a test sheet, run
   the same checks and one export.
4. Only then ask the owner: "Is our Client ID listed and Active under Account Admin, Custom
   Integrations? If not, can you add it?" Say that this can give the app access without a user
   sign-in.

Open: whether current drawing PDFs are also saved under Files (a possible route without the Sheets
API, only if Files is updated whenever Sheets is).

## Before building phase 1

- Sheet export needs `data:write`, which covers every change the account can make. Not approved for
  the live app.
- **Do not add `data:write` to `SCOPES` as is.** `backend/acc/client.py` `_refresh` sends
  `scope: SCOPES`; APS rejects a refresh scope broader than the grant, so every existing connection
  would stop refreshing. Drop `scope` from the refresh call first. Tests pin `SCOPES`.
- Export markup options default to **on** for published and unpublished markups: set all to false.
- The sheet list defaults to the ungrouped collection (pass `collectionId`), and "current" means the
  newest issuance date, future dates included.
- Export takes a sheet id, so finding the latest sheet by number needs the list call too.
- Signed download URLs expire after an hour; never log them.
- Browser automation is not recommended: Autodesk's Acceptable Use Policy restricts automated
  collection unless its docs allow it.
