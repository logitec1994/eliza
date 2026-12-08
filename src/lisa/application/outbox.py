from __future__ import annotations

from collections.abc import Awaitable, Callable
import json
import logging
from typing import Any

from lisa.database.connection import Database

logger = logging.getLogger("lisa.application.outbox")

EventHandler = Callable[[dict[str, Any]], Awaitable[None]]


class OutboxDispatcher:
    """At-least-once event dispatcher backed by SQLite `events` table."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._subscribers: dict[str, list[EventHandler]] = {}

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        self._subscribers.setdefault(event_type, []).append(handler)

    async def process_pending(self, limit: int = 50) -> int:
        with self._db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT id, event_id, event_type, payload_json, attempts
                FROM events
                WHERE status = 'pending'
                  AND next_attempt_at <= strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                ORDER BY id ASC
                LIMIT ?;
                """,
                (limit,),
            ).fetchall()

            claimed: list[tuple[int, str, str, dict[str, Any], int]] = []
            for r in rows:
                eid_pk = int(r["id"])
                attempts = int(r["attempts"]) + 1
                conn.execute(
                    """
                    UPDATE events
                    SET status = 'processing', attempts = ?
                    WHERE id = ?;
                    """,
                    (attempts, eid_pk),
                )
                claimed.append(
                    (
                        eid_pk,
                        str(r["event_id"]),
                        str(r["event_type"]),
                        json.loads(str(r["payload_json"])),
                        attempts,
                    )
                )

        processed_count = 0
        for eid_pk, event_id, event_type, payload, _attempts in claimed:
            handlers = self._subscribers.get(event_type, [])
            try:
                for handler in handlers:
                    await handler({"event_id": event_id, "event_type": event_type, "payload": payload})
            except Exception as exc:
                logger.error(
                    "Outbox event delivery failed",
                    exc_info=exc,
                    extra={"component": "outbox_dispatcher", "event_type": event_type},
                )
                with self._db.transaction() as conn:
                    conn.execute(
                        """
                        UPDATE events
                        SET status = 'pending',
                            last_error = ?,
                            next_attempt_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '+5 seconds')
                        WHERE id = ?;
                        """,
                        (str(exc), eid_pk),
                    )
                continue

            with self._db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE events
                    SET status = 'processed',
                        processed_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                        last_error = NULL
                    WHERE id = ?;
                    """,
                    (eid_pk,),
                )
            processed_count += 1

        return processed_count