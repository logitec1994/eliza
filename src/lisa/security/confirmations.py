from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from lisa.database.connection import Database
from lisa.observability.audit import AuditLogger

ConfirmationStatus = Literal[
    "approved", "rejected", "expired", "cancelled", "not_found", "already_decided",
    "action_mismatch",
]


@dataclass(frozen=True)
class ConfirmationDecision:
    status: ConfirmationStatus
    action_type: str | None = None
    summary: str | None = None
    payload: dict[str, Any] | None = None
    agent_id: str = "lisa"


class ConfirmationManager:
    """Persist expiring, owner-bound, one-time action confirmations."""

    def __init__(
        self,
        db: Database,
        audit_logger: AuditLogger | None = None,
        *,
        ttl_seconds: int = 900,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self._db = db
        self._audit = audit_logger or AuditLogger(db)
        self._ttl = timedelta(seconds=ttl_seconds)

    def request(
        self,
        *,
        person_id: int,
        action_type: str,
        risk_level: str,
        summary: str,
        agent_id: str = "lisa",
        payload: dict[str, Any] | None = None,
        task_id: int | None = None,
        now: datetime | None = None,
    ) -> int:
        if not agent_id.strip():
            raise ValueError("agent_id must be non-empty")
        if risk_level not in {"LOW", "MEDIUM", "HIGH"}:
            raise ValueError("risk_level must be LOW, MEDIUM, or HIGH")
        if not action_type.strip() or not summary.strip():
            raise ValueError("action_type and summary must be non-empty")
        created = _utc(now)
        expires = created + self._ttl
        with self._db.transaction() as conn:
            cursor = conn.execute(
                """INSERT INTO pending_confirmations (
                    person_id, task_id, action_type, risk_level, summary, payload_json,
                    created_at, expires_at, agent_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);""",
                (
                    person_id,
                    task_id,
                    action_type,
                    risk_level,
                    summary,
                    json.dumps(payload or {}, ensure_ascii=False, sort_keys=True),
                    created.isoformat(),
                    expires.isoformat(),
                    agent_id,
                ),
            )
            confirmation_id = int(cursor.lastrowid)
        self._audit.record(
            action="confirmation.requested",
            person_id=person_id,
            entity_type="pending_confirmation",
            entity_id=str(confirmation_id),
            task_id=task_id,
            details={
                "agent_id": agent_id,
                "action_type": action_type,
                "risk_level": risk_level,
            },
        )
        return confirmation_id

    def decide(
        self,
        *,
        confirmation_id: int,
        person_id: int,
        approve: bool,
        now: datetime | None = None,
    ) -> ConfirmationDecision:
        instant = _utc(now)
        target_status = "approved" if approve else "rejected"
        result: ConfirmationDecision
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM pending_confirmations WHERE id = ? AND person_id = ?;",
                (confirmation_id, person_id),
            ).fetchone()
            if row is None:
                result = ConfirmationDecision("not_found")
            elif row["status"] != "pending":
                result = ConfirmationDecision("already_decided")
            elif datetime.fromisoformat(row["expires_at"]) <= instant:
                conn.execute(
                    """UPDATE pending_confirmations SET status = 'expired', decided_at = ?
                       WHERE id = ? AND person_id = ? AND status = 'pending';""",
                    (instant.isoformat(), confirmation_id, person_id),
                )
                result = ConfirmationDecision(
                    "expired", row["action_type"], row["summary"], agent_id=row["agent_id"]
                )
            else:
                conn.execute(
                    """UPDATE pending_confirmations SET status = ?, decided_at = ?
                       WHERE id = ? AND person_id = ? AND status = 'pending';""",
                    (target_status, instant.isoformat(), confirmation_id, person_id),
                )
                result = ConfirmationDecision(
                    target_status,
                    row["action_type"],
                    row["summary"],
                    json.loads(row["payload_json"]) if approve else None,
                    row["agent_id"],
                )

        self._audit.record(
            action=f"confirmation.{result.status}",
            actor_type="person",
            person_id=person_id,
            entity_type="pending_confirmation",
            entity_id=str(confirmation_id),
            details={"agent_id": result.agent_id, "decision": result.status},
        )
        return result

    def cancel(
        self,
        *,
        confirmation_id: int,
        person_id: int,
        now: datetime | None = None,
    ) -> ConfirmationDecision:
        instant = _utc(now)
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM pending_confirmations WHERE id = ? AND person_id = ?;",
                (confirmation_id, person_id),
            ).fetchone()
            if row is None:
                result = ConfirmationDecision("not_found")
            elif row["status"] != "pending":
                result = ConfirmationDecision("already_decided")
            else:
                conn.execute(
                    """UPDATE pending_confirmations SET status = 'cancelled', decided_at = ?
                       WHERE id = ? AND person_id = ? AND status = 'pending';""",
                    (instant.isoformat(), confirmation_id, person_id),
                )
                result = ConfirmationDecision(
                    "cancelled", row["action_type"], row["summary"], agent_id=row["agent_id"]
                )
        self._audit.record(
            action=f"confirmation.{result.status}",
            actor_type="person",
            person_id=person_id,
            entity_type="pending_confirmation",
            entity_id=str(confirmation_id),
            details={"agent_id": result.agent_id},
        )
        return result

    def consume_approved(
        self,
        *,
        confirmation_id: int,
        person_id: int,
        agent_id: str,
        action_type: str,
        payload: dict[str, Any],
    ) -> ConfirmationDecision:
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM pending_confirmations WHERE id = ? AND person_id = ?;",
                (confirmation_id, person_id),
            ).fetchone()
            if row is None:
                result = ConfirmationDecision("not_found")
            elif row["status"] != "approved" or row["consumed_at"] is not None:
                result = ConfirmationDecision("already_decided")
            elif (
                row["agent_id"] != agent_id
                or row["action_type"] != action_type
                or json.loads(row["payload_json"]) != payload
            ):
                result = ConfirmationDecision("action_mismatch")
            else:
                consumed_at = datetime.now(UTC).isoformat()
                conn.execute(
                    """UPDATE pending_confirmations SET consumed_at = ?
                       WHERE id = ? AND person_id = ? AND status = 'approved'
                       AND consumed_at IS NULL;""",
                    (consumed_at, confirmation_id, person_id),
                )
                result = ConfirmationDecision(
                    "approved", row["action_type"], row["summary"], payload, row["agent_id"]
                )
        action = (
            "confirmation.consumed"
            if result.status == "approved"
            else "confirmation.execution_denied"
        )
        self._audit.record(
            action=action,
            actor_type="person",
            person_id=person_id,
            entity_type="pending_confirmation",
            entity_id=str(confirmation_id),
            details={
                "agent_id": agent_id,
                "status": result.status,
                "action_type": action_type,
            },
        )
        return result


def _utc(value: datetime | None) -> datetime:
    current = value or datetime.now(UTC)
    if current.tzinfo is None:
        return current.replace(tzinfo=UTC)
    return current.astimezone(UTC)
