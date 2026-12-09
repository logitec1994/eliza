from pathlib import Path

import pytest

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.tasks.manager import TaskManager


def test_online_backup_restore_integrity_and_data_preservation(tmp_path: Path) -> None:
    source = Database(tmp_path / "live" / "lisa.sqlite3")
    with source.transaction() as conn:
        apply_migrations(conn)
        conn.execute(
            """CREATE TABLE backup_probe (
                   id INTEGER PRIMARY KEY,
                   value TEXT NOT NULL
               );"""
        )
        conn.execute("INSERT INTO backup_probe(value) VALUES ('from-wal');")

    task, created = TaskManager(source).enqueue(
        task_type="internal",
        title="Backup verification task",
        payload={"agent_id": "lisa", "task_id": 73},
    )
    assert created

    backup = source.create_backup(tmp_path / "backups")
    assert backup.is_file()
    assert "-v" in backup.name
    assert Database.integrity_check(backup) == "ok"

    restored_path = Database.restore_from(backup, tmp_path / "restored" / "lisa.sqlite3")
    restored = Database(restored_path)
    assert restored.schema_version() == source.schema_version()
    with restored.connect() as conn:
        probe_row = conn.execute(
            "SELECT value FROM backup_probe WHERE id = 1;"
        ).fetchone()
        assert probe_row[0] == "from-wal"
        task_row = conn.execute(
            "SELECT status, payload_json FROM tasks WHERE id = ?;", (task.id,)
        ).fetchone()
        assert task_row["status"] == "pending"
        assert '"task_id": 73' in task_row["payload_json"]
    assert Database.integrity_check(restored_path) == "ok"

    with pytest.raises(FileExistsError):
        Database.restore_from(backup, restored_path)


def test_backup_refuses_source_and_same_directory_destinations(tmp_path: Path) -> None:
    source = Database(tmp_path / "data" / "lisa.sqlite3")
    with source.transaction() as conn:
        apply_migrations(conn)

    with pytest.raises(ValueError, match="differ"):
        source.backup_to(source.db_path)
    with pytest.raises(ValueError, match="database directory"):
        source.create_backup(source.db_path.parent)
