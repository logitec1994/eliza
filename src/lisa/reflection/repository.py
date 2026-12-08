from __future__ import annotations

from dataclasses import dataclass
import json
import sqlite3
from typing import Any


@dataclass(frozen=True)
class ReflectionResultRecord:
    id: int
    task_id: int
    conversation_id: int
    person_id: int
    from_message_id: int
    to_message_id: int
    idempotency_key: str
    conversation_summary: str
    result: dict[str, Any]
    requires_attention: bool
    created_at: str


class ReflectionRepository:
    def save_result(
        self,
        conn: sqlite3.Connection,
        *,
        task_id: int,
        conversation_id: int,
        person_id: int,
        from_message_id: int,
        to_message_id: int,
        idempotency_key: str,
        conversation_summary: str,
        result: dict[str, Any],
        requires_attention: bool,
    ) -> ReflectionResultRecord:
        conn.execute(
            """
            INSERT OR IGNORE INTO reflection_results (
                task_id, conversation_id, person_id,
                from_message_id, to_message_id, idempotency_key,
                conversation_summary, result_json, requires_attention
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                task_id,
                conversation_id,
                person_id,
                from_message_id,
                to_message_id,
                idempotency_key,
                conversation_summary,
                json.dumps(result, ensure_ascii=False),
                1 if requires_attention else 0,
            ),
        )
        row = conn.execute(
            "SELECT * FROM reflection_results WHERE idempotency_key = ?;",
            (idempotency_key,),
        ).fetchone()
        assert row is not None
        return ReflectionResultRecord(
            id=int(row["id"]),
            task_id=int(row["task_id"]),
            conversation_id=int(row["conversation_id"]),
            person_id=int(row["person_id"]),
            from_message_id=int(row["from_message_id"]),
            to_message_id=int(row["to_message_id"]),
            idempotency_key=str(row["idempotency_key"]),
            conversation_summary=str(row["conversation_summary"]),
            result=json.loads(str(row["result_json"])),
            requires_attention=bool(row["requires_attention"]),
            created_at=str(row["created_at"]),
        )