"""Submittals live read-only probe (submittals plan, Task 0): see backend/submittals_probe.py.

GET only; the local database only (refuses a non-local PG_HOST). Run from the repo root:

    poetry run python scripts/probe_submittals.py --project <id> --anonymize \
        --report backups/probe-submittals.json

`--help` lists the optional inputs (--nya-items, --private-item, --responded-item,
--tool-off-project, --max-calls)."""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the repo root, for `backend`

from backend.submittals_probe import main  # noqa: E402

if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.exit(main())
