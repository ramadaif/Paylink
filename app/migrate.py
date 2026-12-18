
import logging
from pathlib import Path

import psycopg


logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def run_migrations(url: str) -> list[str]:
    applied = []

    with psycopg.connect(url) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )

        result = connection.execute("SELECT name FROM schema_migrations")
        done = set()

        for row in result:
            done.add(row[0])

        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))

        for path in migration_files:
            if path.name in done:
                continue

            sql = path.read_text()
            connection.execute(sql)

            connection.execute(
                "INSERT INTO schema_migrations (name) VALUES (%s)",
                (path.name,),
            )

            applied.append(path.name)
            logger.info("Applied migration %s", path.name)

    return applied
