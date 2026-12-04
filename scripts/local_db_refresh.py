"""Local database refresh: see backend/local_db.py and docs/runbooks/local-db.md.

Copies the live database (`.env.production`, read-only, Entra token) into the local dev database
(`.env.local`) and deletes the copied ACC tokens and OAuth states.

Run from the repo root: `poetry run python scripts/local_db_refresh.py --help`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the repo root, for `backend`

from backend.local_db import refresh_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(refresh_main())
