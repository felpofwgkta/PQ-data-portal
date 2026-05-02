from __future__ import annotations

import argparse
import os
from urllib.parse import urlparse


DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/pq_data_portal"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create the local Postgres database if needed.")
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL))
    return parser.parse_args()


def require_psycopg():
    try:
        import psycopg  # type: ignore
        from psycopg import sql  # type: ignore
    except ImportError as exc:
        raise SystemExit("psycopg is required. Run: pip install -r requirements.txt") from exc
    return psycopg, sql


def maintenance_url(database_url: str) -> tuple[str, str]:
    parsed = urlparse(database_url)
    db_name = parsed.path.lstrip("/")
    if not db_name:
        raise SystemExit("DATABASE_URL must include a database name.")
    admin_url = parsed._replace(path="/postgres").geturl()
    return admin_url, db_name


def main() -> None:
    args = parse_args()
    admin_url, db_name = maintenance_url(args.database_url)
    psycopg, sql = require_psycopg()

    with psycopg.connect(admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("select 1 from pg_database where datname = %s", (db_name,))
            exists = cur.fetchone() is not None
            if exists:
                print(f"database_exists={db_name}")
                return
            cur.execute(sql.SQL("create database {}").format(sql.Identifier(db_name)))
            print(f"database_created={db_name}")


if __name__ == "__main__":
    main()
