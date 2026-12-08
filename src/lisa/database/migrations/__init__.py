from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sqlite3


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


def load_migrations(migrations_dir: Path | None = None) -> list[Migration]:
    target_dir = migrations_dir or Path(__file__).parent
    migrations: list[Migration] = []
    for path in sorted(target_dir.glob("*.sql")):
        prefix, _, raw_name = path.stem.partition("_")
        if not prefix.isdigit():
            raise ValueError(f"Invalid migration filename: {path.name}")
        migrations.append(
            Migration(
                version=int(prefix),
                name=raw_name or path.stem,
                sql=path.read_text(encoding="utf-8"),
            )
        )
    migrations.sort(key=lambda m: m.version)
    return migrations


def _execute_sql_statements(conn: sqlite3.Connection, sql: str) -> None:
    statements = [stmt.strip() for stmt in sql.split(";") if stmt.strip()]
    for stmt in statements:
        conn.execute(f"{stmt};")


def apply_migrations(conn: sqlite3.Connection, migrations_dir: Path | None = None) -> int:
    in_tx = bool(conn.in_transaction)
    if not in_tx:
        conn.execute("BEGIN IMMEDIATE;")
    else:
        conn.execute("SAVEPOINT lisa_migrations;")

    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            """
        )
        applied_rows = conn.execute("SELECT version FROM schema_migrations;").fetchall()
        applied_versions = {int(row["version"]) for row in applied_rows}

        current_version = max(applied_versions, default=0)
        for migration in load_migrations(migrations_dir):
            if migration.version in applied_versions:
                continue
            _execute_sql_statements(conn, migration.sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (?, ?);",
                (migration.version, migration.name),
            )
            current_version = migration.version

        if not in_tx:
            conn.execute("COMMIT;")
        else:
            conn.execute("RELEASE SAVEPOINT lisa_migrations;")
        return current_version
    except Exception:
        try:
            if not in_tx:
                conn.execute("ROLLBACK;")
            else:
                conn.execute("ROLLBACK TO SAVEPOINT lisa_migrations;")
                conn.execute("RELEASE SAVEPOINT lisa_migrations;")
        except sqlite3.Error:
            pass
        raise