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

def _split_sql_statements(sql: str) -> list[str]:
    statements: list[str] = []
    buf: list[str] = []
    in_single_quote = False
    in_line_comment = False
    block_depth = 0
    i = 0
    n = len(sql)

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if in_line_comment:
            buf.append(ch)
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_single_quote:
            buf.append(ch)
            if ch == "'" and nxt == "'":
                buf.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single_quote = False
            i += 1
            continue

        if ch == "-" and nxt == "-":
            in_line_comment = True
            buf.append(ch)
            buf.append(nxt)
            i += 2
            continue

        if ch == "'":
            in_single_quote = True
            buf.append(ch)
            i += 1
            continue

        if ch.isalpha() and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] == "_")):
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            word = sql[i:j].upper()
            if word == "BEGIN":
                block_depth += 1
            elif word == "END" and block_depth > 0:
                block_depth -= 1
            buf.append(sql[i:j])
            i = j
            continue

        if ch == ";" and block_depth == 0:
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf.clear()
            i += 1
            continue

        buf.append(ch)
        i += 1

    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


def _execute_sql_statements(conn: sqlite3.Connection, sql: str) -> None:
    for stmt in _split_sql_statements(sql):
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