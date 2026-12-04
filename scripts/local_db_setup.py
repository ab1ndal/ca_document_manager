"""Local database setup: see backend/local_db.py and docs/runbooks/local-db.md.

Run from the repo root: `poetry run python scripts/local_db_setup.py --help`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the repo root, for `backend`

from backend.local_db import setup_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(setup_main())
