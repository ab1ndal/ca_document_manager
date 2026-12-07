Submittal fixtures used by `tests/test_acc_submittals.py` and `tests/test_submittals_probe.py`.

Anonymized payloads of the live read-only Task 0 probe of a live project (2026-12-07,
`python -m backend.submittals_probe --anonymize`): ids, names, emails, URLs, urns and free
text are replaced by stable fakes (`item-0001`, `user-0005`, `name-0017`, `text-0021`, ...);
the connected account is `user-nya-1`. Two anonymizer artifacts were fixed by hand afterwards
(and in the probe): the keys `createdAt` / `createdBy` had become `id-0011dAt` / `id-0011dBy`,
and one real id in an item's `ballInCourt` list is now `user-0099`. Item, package and spec titles
(they carried trade-partner and vendor names) were replaced afterwards by `title-NNNN`, a
leading INC tag kept; the probe now does the same.

The probe's answers are in the `backend/acc/submittals.py` (A1-A13) and
`backend/sync_submittals.py` (S1-S8) docstrings.
