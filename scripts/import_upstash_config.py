"""Import the v1 increment configs from Upstash Redis into the v2 Postgres store.

Usage (from the repo root; `redis` is not a project dependency any more):

    pip install redis            # ad hoc, into the environment you run this from
    python -m scripts.import_upstash_config --redis-url "rediss://..." [--force] [--dry-run]

- Reads v1 key `config:increments` and `json.loads` it (v1 stored the bare
  `{"INC 1": {...}, ...}` map; a `{"configs": {...}}` wrapper is unwrapped too).
- Always writes a backup to `backups/increments-<UTC timestamp>.json` first.
- Writes it to app config key `"increments"` for `ACC_PROJECT_ID` in the database from
  `.env` (`PG_DB`, default `cadocmgr_dev` when `APP_ENV=dev`).
- Refuses to overwrite an existing v2 config unless `--force`.

Exit codes: 0 imported (or dry run), 1 nothing to import / bad data, 2 config already exists.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

V1_KEY = "config:increments"
V2_KEY = "increments"
REPO_ROOT = Path(__file__).resolve().parent.parent
BACKUP_DIR = REPO_ROOT / "backups"


def read_v1(redis_url: str) -> str | None:
    try:
        import redis  # ad hoc: pip install redis
    except ImportError:
        sys.exit("The 'redis' package is not installed. Run `pip install redis` first.")
    raw = redis.Redis.from_url(redis_url, socket_timeout=15).get(V1_KEY)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return raw


def parse_configs(raw: str) -> dict:
    data = json.loads(raw)
    if isinstance(data, dict) and set(data) == {"configs"} and isinstance(data["configs"], dict):
        data = data["configs"]
    if not isinstance(data, dict):
        raise ValueError(f"expected a JSON object, got {type(data).__name__}")
    return data


def write_backup(raw: str, configs: dict, backup_dir: Path = BACKUP_DIR) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = backup_dir / f"increments-{ts}.json"
    path.write_text(json.dumps({"source_key": V1_KEY, "raw": raw, "configs": configs},
                               indent=2), encoding="utf-8")
    return path


def import_configs(store, project_id: str, configs: dict, force: bool) -> bool:
    """Returns False (and writes nothing) when a config exists and `force` is not set."""
    existing = store.get_config(project_id, V2_KEY)
    if existing and not force:
        return False
    store.set_config(project_id, V2_KEY, configs)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--redis-url", required=True, help="Upstash Redis URL (rediss://...)")
    parser.add_argument("--force", action="store_true", help="overwrite an existing v2 config")
    parser.add_argument("--dry-run", action="store_true",
                        help="read and back up only; do not touch Postgres")
    args = parser.parse_args(argv)

    raw = read_v1(args.redis_url)
    if not raw:
        print(f"No value at {V1_KEY}; nothing to import.", file=sys.stderr)
        return 1
    try:
        configs = parse_configs(raw)
    except ValueError as e:
        print(f"{V1_KEY} is not a usable config: {e}", file=sys.stderr)
        return 1
    backup = write_backup(raw, configs)
    print(f"Backup written: {backup} ({len(configs)} views: {', '.join(sorted(configs))})")
    if args.dry_run:
        return 0

    if str(REPO_ROOT) not in sys.path:  # also works as `python scripts/import_upstash_config.py`
        sys.path.insert(0, str(REPO_ROOT))
    from backend import db
    from backend.pg_store import PostgresStore
    from backend.settings import Settings

    settings = Settings.from_env(require_entra=False)
    pool = db.make_pool(settings, max_size=1)
    pool.open()
    try:
        db.migrate(pool)
        store = PostgresStore(pool)
        if not import_configs(store, settings.project_id, configs, args.force):
            print(f"A v2 '{V2_KEY}' config already exists in {settings.pg_db}; "
                  "re-run with --force to overwrite.", file=sys.stderr)
            return 2
    finally:
        pool.close()
    print(f"Imported into {settings.pg_db} (project {settings.project_id}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
