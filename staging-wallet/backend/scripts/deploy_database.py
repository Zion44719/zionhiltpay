"""Repeatable deployment migrations, serialized across API/worker restarts."""
import hashlib
from pathlib import Path

import psycopg2
from sqlalchemy.engine import make_url

from app.core.config import settings

LOCK_ID = 871459312617


def upgrade(connection, directory=None):
    directory = directory or Path(__file__).resolve().parents[2] / "db"
    connection.autocommit = True
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        try:
            cursor.execute("SELECT to_regclass('users')")
            exists = cursor.fetchone()[0]
            if exists is None:
                cursor.execute("BEGIN")
                try:
                    cursor.execute((directory / "schema.sql").read_text(encoding="utf-8"))
                    cursor.execute("COMMIT")
                except Exception:
                    cursor.execute("ROLLBACK")
                    raise
            cursor.execute("CREATE TABLE IF NOT EXISTS deployment_migrations (name TEXT PRIMARY KEY, checksum TEXT NOT NULL)")
            for migration in sorted((directory / "migrations").glob("*.sql")):
                sql = migration.read_text(encoding="utf-8")
                checksum = hashlib.sha256(sql.encode()).hexdigest()
                cursor.execute("SELECT checksum FROM deployment_migrations WHERE name=%s", (migration.name,))
                previous = cursor.fetchone()
                if previous:
                    if previous[0] != checksum:
                        raise RuntimeError("A previously applied migration changed; add a new migration instead")
                    continue
                # SQL files own their BEGIN/COMMIT boundaries (including enum
                # upgrades). Each is repeatable if a process dies before recording.
                cursor.execute(sql)
                cursor.execute("INSERT INTO deployment_migrations(name,checksum) VALUES (%s,%s)", (migration.name,checksum))
        finally:
            cursor.execute("ROLLBACK")
            cursor.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))


def main():
    settings.validate_payments()
    url = make_url(settings.SYNC_DATABASE_URL).set(drivername="postgresql")
    with psycopg2.connect(url.render_as_string(hide_password=False), connect_timeout=10) as connection:
        upgrade(connection)
    print("Database deployment migrations completed")


if __name__ == "__main__":
    main()
