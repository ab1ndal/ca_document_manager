# Runbook: "What counts as NYA" (shared NYA parties)

Plan: `docs/superpowers/plans/2026-12-09-shared-nya-parties.md` (Phase 1). Release 2.12.0.

## What it is

One project setting, shared by RFIs and submittals (`app_config` `nya_parties`, a versioned
settings doc; no migration). An RFI or submittal counts as NYA's (sticky mark, Received by NYA,
With NYA now) when the connected ACC login, a picked company / role, or an NYA person (people of
a picked company, people added by hand, minus people taken out from their day on) is or ever was
an assignee / co-reviewer (RFIs) or ball in court / manager / reviewer (submittals).

- **Absent = today's behaviour, byte for byte.** Until a PM applies the setting: the RFI received
  rule stays `{"ref": "connection"}`, `projects.involvement_hash` is unchanged, submittals read the
  old `nya_parties:submittal` key. Nothing regroups on deploy.
- **First apply** writes the doc, switches the stored RFI received rule's `{"ref": "connection"}`
  people values to `{"ref": "nya"}` (other values kept) and applies both kinds' rules under the
  RFI then submittal sync locks. Before the first apply, setup shows today's setting as a doc
  (the old submittal picks, companies with "Include its people" off), so applying it unchanged
  only switches the rule.
- **Members** are derived on read from `people.company` (RFI activity / Submittals export). ACC
  doesn't let the app read a company's member list (403 for a non-admin account), so people are
  added once they show up, or by hand. New members count automatically and are audited once
  (`nya_member_found`; bookkeeping in config `nya_parties_known`, not a view input).
- **Typed matching**: company / role picks match only entries of that `type`; never untyped ids or
  plain text.
- **Answers by NYA people (D5)**: off by default (`answersByPeople` in the doc); Project setup -> What counts as NYA -> "Count answers by any NYA person as NYA's answer" (2.13.0), saved through Review changes -> Apply. UCSF: on since 2026-12-10 (CLI apply).
  On: a response by any NYA person counts for the #53 "answered as co-reviewer" group rule and
  "Responded by NYA". The "with NYA since" / awaiting state still uses the account only.
- **Marks are permanent.** Removing a pick undoes only submittal marks that pick alone made;
  people taken out keep their past marks and their RFI history before that day.

## API / CLI

- `GET /api/projects/{pid}/settings/nya`, `POST .../settings/nya/preview` `{doc}`,
  `PUT .../settings/nya` `{version, doc, previewHash}` (`edit_settings`; 409 `preview_stale`,
  `stale_settings`, `sync_running` (both lock waits share 45 s, inside the browser's 120 s);
  422 `bad_settings`). A confirm writes the document and the received rule's switch to the NYA
  people in one transaction with one `nya_parties_updated` audit row, whatever kinds are on.
  Removed picks wait in the document's `pendingRemovals` until a submittal pass undid their
  marks (the confirm's own, else the next sync's). The old
  `.../settings/nya-parties?kind=submittal` routes answer until the shared doc is saved; then
  GET reads the shared picks (`movedToShared: true`) and PUT / preview answer 409
  `moved_to_shared`.
- `python -m backend.conditions_cli nya-parties save --project <id> --out <file>` /
  `preview --project <id> --from <file>` / `apply --project <id> --from <file> [--confirm]
  [--by <upn>] [--backup <file>]` (`apply` is for an edited proposal only). The file is
  `{"doc": {...}}`; `save` / backups are `{projectId, saved, doc, receivedRule}`.
- Rollback: `rollback --project <id> --from <backup> [--confirm] [--by <upn>] [--backup <file>]`.
  Without `--confirm` it prints what would change; with it, it backs up the current state, then
  under the RFI and submittal sync locks (one connection, as `apply`) writes the backup's doc and
  received rule in one transaction with one `nya_parties_updated` audit row (`rollback: true`)
  and re-derives each enabled kind. A backup with `saved: false` clears the setting (back to "no
  setting": today's behaviour, the old submittal picks; the version moves on). Picks the backup
  lacks wait in `pendingRemovals` (saved backups). Marks stay. A file that is not a backup of
  this project: exit 2; a sync held a lock / changed meanwhile: exit 1.
- Party names: `python -m backend.catalog_cli party-names --project <id> [--dry-run]` fills company
  / role names from stored RFI activity (the sync's activity crawl keeps them current).

## Rollout (UCSF)

1. Local: `scripts/local_db_refresh.py`; `snapshot_cli take` (before); write `ucsf-nya.json`
   (`{"doc": {"v": 1, "picks": [{"kind": "company", "id": "<NYA company id>", "members": true}],
   "people": {"added": [], "removed": []}, "names": {}}}`; the id is in `nya_parties save` output
   once the company is picked in setup locally); `conditions_cli nya-parties preview --from
   ucsf-nya.json`; check the examples with the user; `apply --confirm`; `snapshot_cli take`
   (after); `snapshot_cli moves before after --allow review->items`; the All-group difference must
   equal the preview's `newlyMarked`.
2. Live (deploy merged, user's OK for the write; `ENV_FILE=.env.production PG_ALLOW_REMOTE=1`
   from a worktree of the deployed `main`): `snapshot_cli take`, `nya-parties save --out
   backups/...`, `preview` (counts must match the local run within items changed since the
   refresh), then the PM applies it in the app (Project setup -> What counts as NYA -> Review
   changes -> Apply) or `apply --confirm`; `snapshot_cli take` + `moves`; spot-check 5 newly
   listed RFIs and the submittals in ACC.
3. A wrong apply can't be undone for RFI marks (rollback restores the rule and groups only).
4. After a week: check `nya_member_found` audit rows.

## Known limits

- Submittals have no activity API: a ball-in-court holder / manager from before the first
  submittal sync that left no review task can't be recovered.
- The preview's submittal side is counts only (no examples), and the RFI side counts history
  re-derivation only (no separate "now" split); RFIs with unread history are marked once the
  history crawl reads them.
