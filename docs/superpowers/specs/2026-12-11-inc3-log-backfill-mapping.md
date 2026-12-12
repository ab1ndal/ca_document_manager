# INC 3 Excel log → NYA columns: one-time backfill mapping

Date: 2026-12-11. Agreed with the user column by column. Source: `backups/INC3-log-2026-12-11.xlsx`
(git-ignored copy of "INC 3 - RFI & Submittal Log.xlsx"), sheet `RFIs`, header row 8, 4,244 rows,
4,145 distinct RFI numbers (repeated numbers = review rounds, as `engr_backfill_cli`). Project
`b473ef72-b524-429c-bb7e-a657af7433ea` (19361 - UCSF HDH).

Rules for every column: empty cells only; RFI numbers matched as `reconcile-log`; repeated log rows →
review rounds as the Engr backfill; dry run by default (counts + lists by RFI number, never ids); written
with the operator's identity (person-written, so auto-fill never overwrites them); nothing written live
before the user OKs the dry run. Runs only from a deployed build (migration 32 must be live first).

| Log column | App column (type, scope) | Cleaning |
|---|---|---|
| INFO/NMA/ACD/RFI | INFO / NMA / ACD / RFI (choice: RFI / ACD / INFO / NMA, INC 3) | case-insensitive match to an option; anything else listed, not written |
| CCD # | CCD# (number, INC 3) | plain numbers only; anything else listed, not written |
| NMA/ACD # | ACD / NMA # (number, INC 3) | plain numbers only; anything else listed |
| Drawing / Spec Impact | Drawing / Spec Impacted (text, project) | answers unified: yes/YES → `Yes`, drawing → `Drawing`, written nma → `Written NMA`; drawing refs as written; line breaks / `;` → `"; "`; strip PDF file suffixes `_YYMMDD[-n][ (n)].pdf` and `.pdf` (keep sheet revisions like `-3`); strip leading `BB Studio:` / `Studio:` / `BB:` markers; trailing `.` and duplicates dropped; other notes as written (listed) |
| Addl Notes | Additional Notes (notes, project) | as written, line breaks kept |
| Detail Ref | Reference detail (text, project) | as written, line breaks → `"; "`; skip RFI 1509.2 (pasted description) and 4739 (`f4`), listed |
| SEQ | Sequence (text, INC 3) | `,` → `", "` between items, `all` → `All`; ranges and `?` as written |
| Critical enough to merit R&R request… | **new** "Critical enough to merit R&R" (yes/no, project; created by the import with `--create-column`, audited) | Y/Yes → yes, N/No → no (case-insensitive); anything else listed |
| SSK# | — not imported | auto-fill (Files column, rule "SSK") fills from ACC; then a **check report** compares the auto-filled file names per RFI with the log's SSK# text (match / only in log / only in ACC), by RFI number |
| Engr | Engineer assigned | already backfilled (`engr_backfill_cli`); not part of this run |
| Hot RFIs, version, Status of NMA/ ACD | — | skipped (Status column is empty in the log) |

Notes:
- SSK# today is an empty Text column on live; the Files SSK# replaces it (archive the Text one, create a
  project Files column "SSK#" with rule contains "SSK").
- "Reference detail" gets its rule turned on after this import (runbook `docs/runbooks/autofill-columns.md`).
