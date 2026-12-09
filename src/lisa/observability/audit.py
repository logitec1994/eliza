from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any

from lisa.database.connection import Database

_SECRET_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "token",
        "bot_token",
        "secret",
        "password",
        "passwd",
        "authorization",
        "cookie",
        "private_key",
        "access_token",
        "refresh_token",
    }
)

_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._\-~+/=]+")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password|passwd)\b(\s*[:=]\s*)([^\s,;\"']+)"
)


def mask_secrets(value: Any) -> Any:
    if isinstance(value, dict):
        masked: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).lower() in _SECRET_KEYS:
                masked[str(k)] = "***REDACTED***"
            else:
                masked[str(k)] = mask_secrets(v)
        return masked
    if isinstance(value, list):
        return [mask_secrets(item) for item in value]
    if isinstance(value, str):
        text = _BEARER_RE.sub(r"\1***REDACTED***", value)
        text = _KV_SECRET_RE.sub(r"\1\2***REDACTED***", text)
        return text
    return value


@dataclass(frozen=True)
class AuditEntry:
    id: int
    actor_type: str
    actor_id: str | None
    person_id: int | None
    action: str
    entity_type: str | None
    entity_id: str | None
    task_id: int | None
    session_id: int | None
    details: dict[str, Any]
    created_at: str


class AuditLogger:
    def __init__(self, db: Database) -> None:
        self._db = db

    def record(
        self,
        *,
        action: str,
        actor_type: str = "system",
        actor_id: str | None = None,
        person_id: int | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        task_id: int | None = None,
        session_id: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> int:
        safe_details = mask_secrets(details or {})
        with self._db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_log (
                    actor_type, actor_id, person_id, action,
                    entity_type, entity_id, task_id, session_id, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    actor_type,
                    actor_id,
                    person_id,
                    action,
                    entity_type,
                    str(entity_id) if entity_id is not None else None,
                    task_id,
                    session_id,
                    json.dumps(safe_details, ensure_ascii=False),
                ),
            )
            return int(cur.lastrowid)

    def recent(self, *, limit: int = 20) -> list[AuditEntry]:
        safe_limit = max(1, min(500, int(limit)))
        with self._db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM audit_log
                ORDER BY id DESC
                LIMIT ?;
                """,
                (safe_limit,),
            ).fetchall()
        return [
            AuditEntry(
                id=int(r["id"]),
                actor_type=str(r["actor_type"]),
                actor_id=r["actor_id"],
                person_id=int(r["person_id"]) if r["person_id"] is not None else None,
                action=str(r["action"]),
                entity_type=r["entity_type"],
                entity_id=r["entity_id"],
                task_id=int(r["task_id"]) if r["task_id"] is not None else None,
                session_id=int(r["session_id"]) if r["session_id"] is not None else None,
                details=json.loads(str(r["details_json"] or "{}")),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]