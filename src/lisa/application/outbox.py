from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any

from lisa.database.connection import Database

logger = logging.getLogger("lisa.application.outbox")

EventHandler = Callable[[dict[str, Any]], Awaitable[None]]


class OutboxDispatcher:
    """At-least-once event dispatcher backed by SQLite `events` table with retry & recovery."""

    def __init__(self, db: Database, *, max_attempts: int = 5) -> None:
        self._db = db
        self._max_attempts = max_attempts
        self._subscribers: dict[str, list[EventHandler]] = {}

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        self._subscribers.setdefault(event_type, []).append(handler)

    def recover_stuck_events(self) -> int:
        with self._db.transaction() as conn:
            cur = conn.execute(
                "UPDATE events SET status = 'pending' WHERE status = 'processing';"
            )
            return cur.rowcount

    async def process_pending(self, limit: int = 50) -> int:
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()

        with self._db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT id, event_id, event_type, payload_json, attempts
                FROM events
                WHERE status = 'pending'
                  AND next_attempt_at <= ?
                ORDER BY id ASC
                LIMIT ?;
                """,
                (now_iso, limit),
            ).fetchall()

            claimed: list[tuple[int, str, str, dict[str, Any], int]] = []
            for r in rows:
                eid_pk = int(r["id"])
                attempts = int(r["attempts"]) + 1
                cur = conn.execute(
                    """
                    UPDATE events
                    SET status = 'processing', attempts = ?
                    WHERE id = ? AND status = 'pending';
                    """,
                    (attempts, eid_pk),
                )
                if cur.rowcount == 0:
                    continue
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
        for eid_pk, event_id, event_type, payload, attempts in claimed:
            handlers = self._subscribers.get(event_type, [])
            try:
                for handler in handlers:
                    await handler(
                        {"event_id": event_id, "event_type": event_type, "payload": payload}
                    )
            except Exception as exc:
                logger.error(
                    "Outbox event delivery failed",
                    exc_info=exc,
                    extra={"component": "outbox_dispatcher", "event_type": event_type},
                )
                with self._db.transaction() as conn:
                    if attempts >= self._max_attempts:
                        conn.execute(
                            """
                            UPDATE events
                            SET status = 'failed', last_error = ?
                            WHERE id = ?;
                            """,
                            (str(exc), eid_pk),
                        )
                    else:
                        backoff_sec = min(60, 2 ** (attempts - 1))
                        next_iso = (
                            datetime.now(timezone.utc) + timedelta(seconds=backoff_sec)
                        ).isoformat()
                        conn.execute(
                            """
                            UPDATE events
                            SET status = 'pending',
                                last_error = ?,
                                next_attempt_at = ?
                            WHERE id = ?;
                            """,
                            (str(exc), next_iso, eid_pk),
                        )
                continue

            with self._db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE events
                    SET status = 'processed',
                        processed_at = ?,
                        last_error = NULL
                    WHERE id = ?;
                    """,
                    (datetime.now(timezone.utc).isoformat(), eid_pk),
                )
            processed_count += 1

        return processed_count