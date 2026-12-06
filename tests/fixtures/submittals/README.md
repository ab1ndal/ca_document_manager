Submittal fixtures used by `tests/test_acc_submittals.py`.

These are documented-example payloads (APS Submittals reference pages, read 2026-12-06) with
stable fake ids, written before the Task 0 live probe ran. Task 0 (`scripts/probe_submittals.py
--anonymize`) replaces them with anonymized UCSF payloads; the adapter assumptions they encode
are listed in the plan's Task 0 check 14 and in the `backend/acc/submittals.py` docstring.
