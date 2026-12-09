from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


class Database:
    """SQLite connection manager with WAL, busy_timeout, and short transactions."""

    def __init__(self, db_path: str | Path, busy_timeout_ms: int = 5000) -> None:
        self.db_path = Path(db_path)
        self.busy_timeout_ms = busy_timeout_ms
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            timeout=self.busy_timeout_ms / 1000.0,
            isolation_level=None,  # Explicit transaction control
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)};")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.execute("COMMIT;")
        except Exception:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def schema_version(self) -> int:
        if not self.db_path.is_file():
            raise FileNotFoundError(self.db_path)
        with self.connect() as conn:
            tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table';"
                ).fetchall()
            }
            if "schema_migrations" in tables:
                row = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migrations;"
                ).fetchone()
                return int(row[0]) if row is not None else 0
            return int(conn.execute("PRAGMA user_version;").fetchone()[0])

    @staticmethod
    def integrity_check(path: str | Path) -> str:
        target = Path(path).expanduser().resolve()
        if not target.is_file():
            raise FileNotFoundError(target)
        uri = f"{target.as_uri()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as conn:
            result = conn.execute("PRAGMA integrity_check;").fetchone()
            status = str(result[0]) if result is not None else "no result"
            if status != "ok":
                raise sqlite3.DatabaseError(f"SQLite integrity_check failed: {status}")
            foreign_key_error = conn.execute("PRAGMA foreign_key_check;").fetchone()
            if foreign_key_error is not None:
                raise sqlite3.DatabaseError(
                    f"SQLite foreign_key_check failed: {tuple(foreign_key_error)}"
                )
            return status

    def backup_to(self, destination: str | Path) -> Path:
        destination_path = Path(destination).expanduser().resolve()
        if destination_path == self.db_path.expanduser().resolve():
            raise ValueError("Backup destination must differ from the source database")
        if destination_path.exists():
            raise FileExistsError(destination_path)
        if destination_path.parent == self.db_path.resolve().parent:
            raise ValueError("Backups must be stored in a separate directory")
        self.schema_version()
        _online_copy(self.db_path, destination_path, operation="backup")
        return destination_path

    def create_backup(self, backup_dir: str | Path) -> Path:
        directory = Path(backup_dir).expanduser().resolve()
        if directory == self.db_path.expanduser().resolve().parent:
            raise ValueError("Backup directory must differ from the database directory")
        version = self.schema_version()
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
        destination = directory / f"{self.db_path.stem}-{timestamp}-v{version}.sqlite3"
        return self.backup_to(destination)

    @classmethod
    def restore_from(cls, backup_path: str | Path, destination: str | Path) -> Path:
        source = Path(backup_path).expanduser().resolve()
        target = Path(destination).expanduser().resolve()
        if source == target:
            raise ValueError("Restore destination must differ from the backup")
        if target.exists():
            raise FileExistsError(target)
        cls.integrity_check(source)
        _online_copy(source, target, operation="restore")
        restored = cls(target)
        try:
            if restored.schema_version() <= 0:
                raise sqlite3.DatabaseError("Restored database has no applied schema migrations")
            with restored.transaction() as conn:
                conn.execute("SELECT 1;")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return target


def _online_copy(source_path: Path, destination_path: Path, *, operation: str) -> None:
    logger = logging.getLogger("lisa.database")
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    if destination_path.exists():
        raise FileExistsError(destination_path)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination_path.name}.", suffix=".tmp", dir=destination_path.parent
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    source: sqlite3.Connection | None = None
    target: sqlite3.Connection | None = None
    try:
        source = sqlite3.connect(source_path, timeout=30)
        target = sqlite3.connect(temporary_path, timeout=30)
        source.backup(target, pages=256, sleep=0.05)
        target.commit()
        check = target.execute("PRAGMA integrity_check;").fetchone()
        if check is None or str(check[0]) != "ok":
            raise sqlite3.DatabaseError(
                f"SQLite integrity_check failed: {check[0] if check else 'no result'}"
            )
        foreign_key_error = target.execute("PRAGMA foreign_key_check;").fetchone()
        if foreign_key_error is not None:
            raise sqlite3.DatabaseError(
                f"SQLite foreign_key_check failed: {tuple(foreign_key_error)}"
            )
        target.execute("BEGIN IMMEDIATE;")
        target.execute("ROLLBACK;")
        target.close()
        target = None
        source.close()
        source = None
        os.link(temporary_path, destination_path)
        logger.info(
            "SQLite database %s completed",
            operation,
            extra={"component": "database", "event_type": f"database.{operation}.completed"},
        )
    except Exception:
        logger.exception(
            "SQLite database %s failed",
            operation,
            extra={"component": "database", "event_type": f"database.{operation}.failed"},
        )
        raise
    finally:
        if target is not None:
            target.close()
        if source is not None:
            source.close()
        temporary_path.unlink(missing_ok=True)
