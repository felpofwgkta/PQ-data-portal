from __future__ import annotations

import argparse
import os
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Apply SQL migrations to Supabase/Postgres.")
    parser.add_argument("--database-url", default=os.getenv("SUPABASE_DB_URL") or os.getenv("DATABASE_URL"))
    parser.add_argument("--migrations-dir", default="migrations")
    return parser.parse_args()


def require_psycopg():
    try:
        import psycopg  # type: ignore
    except ImportError as exc:
        raise SystemExit("psycopg is required. Install requirements.txt first.") from exc
    return psycopg


def main() -> None:
    args = parse_args()
    if not args.database_url:
        raise SystemExit("Set SUPABASE_DB_URL or DATABASE_URL.")

    migration_paths = sorted(Path(args.migrations_dir).glob("*.sql"))
    if not migration_paths:
        raise SystemExit(f"No migration files found in {args.migrations_dir}")

    psycopg = require_psycopg()
    with psycopg.connect(args.database_url) as conn:
        with conn.cursor() as cur:
            for path in migration_paths:
                sql = path.read_text(encoding="utf-8")
                cur.execute(sql)
                print(f"applied={path}")
        conn.commit()


if __name__ == "__main__":
    main()
