from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from lisa.database.connection import Database
from lisa.observability.audit import AuditLogger

NotificationSender = Callable[[int, int | None, str], Awaitable[bool]]


@dataclass(frozen=True)
class ProactiveDecision:
    status: str  # 'sent' | 'suppressed' | 'failed'
    notification_id: int
    reason: str | None = None


class ProactiveNotifier:
    """Sends proactive messages with per-person/topic cooldown & daily cap protection."""

    def __init__(
        self,
        *,
        db: Database,
        audit_logger: AuditLogger | None = None,
        sender: NotificationSender | None = None,
        cooldown_minutes: int = 60,
        max_per_day: int = 10,
    ) -> None:
        self._db = db
        self._audit = audit_logger or AuditLogger(db)
        self._sender = sender
        self._cooldown = timedelta(minutes=max(0, cooldown_minutes))
        self._max_per_day = max(1, max_per_day)

    def _check_suppression(
        self,
        *,
        person_id: int,
        topic_key: str,
        now: datetime,
    ) -> str | None:
        day_start_iso = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        with self._db.transaction() as conn:
            day_count_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM proactive_notifications
                WHERE person_id = ?
                  AND status = 'sent'
                  AND created_at >= ?;
                """,
                (person_id, day_start_iso),
            ).fetchone()
            day_count = int(day_count_row["cnt"]) if day_count_row else 0
            if day_count >= self._max_per_day:
                return "daily_cap_reached"

            if self._cooldown.total_seconds() > 0:
                last_row = conn.execute(
                    """
                    SELECT created_at
                    FROM proactive_notifications
                    WHERE person_id = ?
                      AND topic_key = ?
                      AND status = 'sent'
                    ORDER BY id DESC
                    LIMIT 1;
                    """,
                    (person_id, topic_key),
                ).fetchone()
                if last_row is not None:
                    last_dt = datetime.fromisoformat(str(last_row["created_at"]))
                    if last_dt.tzinfo is None:
                        last_dt = last_dt.replace(tzinfo=timezone.utc)
                    if (now - last_dt) < self._cooldown:
                        return "cooldown_active"
        return None

    async def notify(
        self,
        *,
        person_id: int,
        conversation_id: int | None,
        topic_key: str,
        message_text: str,
        now: datetime | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ProactiveDecision:
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        now_iso = current.isoformat()
        suppress_reason = self._check_suppression(
            person_id=person_id,
            topic_key=topic_key,
            now=current,
        )
        if suppress_reason is not None:
            with self._db.transaction() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO proactive_notifications (
                        person_id, conversation_id, topic_key, message_text,
                        status, reason, created_at
                    ) VALUES (?, ?, ?, ?, 'suppressed', ?, ?);
                    """,
                    (
                        person_id,
                        conversation_id,
                        topic_key,
                        message_text,
                        suppress_reason,
                        now_iso,
                    ),
                )
                notif_id = int(cur.lastrowid)
            self._audit.record(
                action="proactive.suppressed",
                actor_type="proactive_notifier",
                person_id=person_id,
                entity_type="proactive_notification",
                entity_id=notif_id,
                details={"topic_key": topic_key, "reason": suppress_reason, **(metadata or {})},
            )
            return ProactiveDecision(
                status="suppressed", notification_id=notif_id, reason=suppress_reason
            )

        delivered = True
        if self._sender is not None:
            delivered = bool(await self._sender(person_id, conversation_id, message_text))

        status = "sent" if delivered else "failed"
        reason = None if delivered else "sender_returned_false"
        with self._db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO proactive_notifications (
                    person_id, conversation_id, topic_key, message_text,
                    status, reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    person_id,
                    conversation_id,
                    topic_key,
                    message_text,
                    status,
                    reason,
                    now_iso,
                ),
            )
            notif_id = int(cur.lastrowid)

        self._audit.record(
            action=f"proactive.{status}",
            actor_type="proactive_notifier",
            person_id=person_id,
            entity_type="proactive_notification",
            entity_id=notif_id,
            details={"topic_key": topic_key, "reason": reason, **(metadata or {})},
        )
        return ProactiveDecision(status=status, notification_id=notif_id, reason=reason)