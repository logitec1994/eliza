from datetime import datetime, timedelta, timezone
from pathlib import Path

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.identity import IdentityRepository
from lisa.observability.audit import AuditLogger
from lisa.observability.diagnostics import collect_diagnostics
from lisa.proactive.notifier import ProactiveNotifier


async def test_audit_redaction_proactive_cooldown_and_diagnostics(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    ident = IdentityRepository()
    with db.transaction() as conn:
        person, _ = ident.get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="777", display_name="User"
        )
        now_iso = datetime.now(timezone.utc).isoformat()
        user_row = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1;").fetchone()
        if user_row is not None:
            user_id = int(user_row["id"])
        else:
            cols = [r["name"] for r in conn.execute("PRAGMA table_info(users);").fetchall()]
            if "person_id" in cols and "platform" in cols and "external_user_id" in cols:
                user_id = int(
                    conn.execute(
                        "INSERT INTO users (person_id, platform, external_user_id) VALUES (?, 'telegram', '777') RETURNING id;",
                        (person.id,),
                    ).fetchone()["id"]
                )
            else:
                user_id = int(
                    conn.execute(
                        "INSERT INTO users (person_id) VALUES (?) RETURNING id;",
                        (person.id,),
                    ).fetchone()["id"]
                )
        conv_id = int(
            conn.execute(
                "INSERT INTO conversations (person_id, user_id, status, started_at, last_activity_at) VALUES (?, ?, 'active', ?, ?) RETURNING id;",
                (person.id, user_id, now_iso, now_iso),
            ).fetchone()["id"]
        )

    audit = AuditLogger(db)
    audit.record(
        action="llm.request",
        actor_type="router",
        person_id=person.id,
        details={
            "api_key": "sk-secret-value",
            "note": "Bearer super-secret-token-123",
            "model": "gemma-4-E4B-it-qat",
        },
    )
    entries = audit.recent(limit=5)
    assert len(entries) == 1
    assert entries[0].details["api_key"] == "***REDACTED***"
    assert "***REDACTED***" in entries[0].details["note"]
    assert entries[0].details["model"] == "gemma-4-E4B-it-qat"

    sent_messages: list[str] = []

    async def fake_sender(pid: int, cid: int | None, text: str) -> bool:
        sent_messages.append(f"{pid}:{cid}:{text}")
        return True

    notifier = ProactiveNotifier(
        db=db,
        audit_logger=audit,
        sender=fake_sender,
        cooldown_minutes=60,
        max_per_day=5,
    )
    t0 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    d1 = await notifier.notify(
        person_id=person.id,
        conversation_id=conv_id,
        topic_key="task_reminder",
        message_text="Пора проверить задачу",
        now=t0,
    )
    d2 = await notifier.notify(
        person_id=person.id,
        conversation_id=conv_id,
        topic_key="task_reminder",
        message_text="Пора проверить задачу ещё раз",
        now=t0 + timedelta(minutes=20),
    )
    d3 = await notifier.notify(
        person_id=person.id,
        conversation_id=conv_id,
        topic_key="task_reminder",
        message_text="Снова напоминаю",
        now=t0 + timedelta(minutes=65),
    )

    assert d1.status == "sent"
    assert d2.status == "suppressed"
    assert d2.reason == "cooldown_active"
    assert d3.status == "sent"
    assert len(sent_messages) == 2

    diag = collect_diagnostics(db, recent_audit_limit=10)
    assert diag["schema_version"] == 9
    assert diag["journal_mode"].lower() == "wal"
    assert len(diag["recent_audit"]) >= 4