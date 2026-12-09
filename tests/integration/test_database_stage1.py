from pathlib import Path
import sqlite3
import threading

import pytest

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.conversations import ConversationRepository
from lisa.database.repositories.identity import IdentityRepository
from lisa.database.repositories.tasks_outbox import TaskOutboxRepository


def test_migrations_and_wal_mode(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        version = apply_migrations(conn)
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]

    assert version == 8
    assert str(mode).lower() == "wal"
    assert fk == 1


def test_foreign_key_and_identity_isolation(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    ident_repo = IdentityRepository()
    conv_repo = ConversationRepository()

    with pytest.raises(sqlite3.IntegrityError):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO users (person_id, platform, external_user_id) VALUES (999, 'telegram', '1');"
            )

    with db.transaction() as conn:
        person_a, tg_a = ident_repo.get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="1001", display_name="User A"
        )
        alt_tg_a = ident_repo.link_external_user(
            conn, person_id=person_a.id, platform="telegram", external_user_id="1002"
        )
        person_b, tg_b = ident_repo.get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="2001", display_name="User B"
        )

        assert alt_tg_a.person_id == person_a.id
        assert person_a.id != person_b.id

        conv_a = conv_repo.get_or_create_active(conn, person_id=person_a.id, user_id=tg_a.id)
        conv_b = conv_repo.get_or_create_active(conn, person_id=person_b.id, user_id=tg_b.id)

        conv_repo.append_message(
            conn,
            conversation_id=conv_a.id,
            person_id=person_a.id,
            user_id=tg_a.id,
            role="user",
            content="Secret A",
            platform_message_id="msg-a-1",
        )
        conv_repo.append_message(
            conn,
            conversation_id=conv_b.id,
            person_id=person_b.id,
            user_id=tg_b.id,
            role="user",
            content="Secret B",
            platform_message_id="msg-b-1",
        )

    with db.connect() as conn:
        msgs_a = conv_repo.list_messages_for_person(conn, person_id=person_a.id)
        msgs_b = conv_repo.list_messages_for_person(conn, person_id=person_b.id)

    assert [m.content for m in msgs_a] == ["Secret A"]
    assert [m.content for m in msgs_b] == ["Secret B"]


def test_task_idempotency_outbox_and_concurrent_writes(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3", busy_timeout_ms=5000)
    with db.transaction() as conn:
        apply_migrations(conn)

    repo = TaskOutboxRepository()
    with db.transaction() as conn:
        t1, created1 = repo.create_task(
            conn, task_type="internal", title="Check status", idempotency_key="key-1"
        )
        t2, created2 = repo.create_task(
            conn, task_type="internal", title="Check status", idempotency_key="key-1"
        )
        ev1 = repo.enqueue_event(conn, event_id="evt-1", event_type="task.created", payload={"id": t1.id})
        ev2 = repo.enqueue_event(conn, event_id="evt-1", event_type="task.created", payload={"id": t1.id})
        repo.transition_task(conn, task_id=t1.id, to_status="running", reason="worker_claim")

    assert created1 is True
    assert created2 is False
    assert t1.id == t2.id
    assert ev1 is True
    assert ev2 is False

    errors: list[BaseException] = []

    def writer_thread(worker_idx: int) -> None:
        try:
            for step in range(15):
                with db.transaction() as conn:
                    repo.enqueue_event(
                        conn,
                        event_id=f"w-{worker_idx}-s-{step}",
                        event_type="diagnostic.ping",
                        payload={"worker": worker_idx, "step": step},
                    )
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer_thread, args=(i,)) for i in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert not errors
    with db.connect() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM events WHERE event_type = 'diagnostic.ping';").fetchone()[0]
        ev_rows = conn.execute("SELECT COUNT(*) FROM task_events WHERE task_id = ?;", (t1.id,)).fetchone()[0]

    assert cnt == 60
    assert ev_rows == 2