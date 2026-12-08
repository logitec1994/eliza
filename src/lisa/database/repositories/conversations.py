from __future__ import annotations

from dataclasses import dataclass
import sqlite3
from typing import Literal

MessageRole = Literal["user", "assistant", "system", "tool"]


@dataclass(frozen=True)
class ConversationRecord:
    id: int
    person_id: int
    user_id: int
    status: str
    started_at: str
    last_activity_at: str
    completed_at: str | None


@dataclass(frozen=True)
class MessageRecord:
    id: int
    conversation_id: int
    person_id: int
    user_id: int | None
    role: str
    content: str
    platform_message_id: str | None
    reply_to_platform_message_id: str | None
    created_at: str


class ConversationRepository:
    def get_or_create_active(
        self,
        conn: sqlite3.Connection,
        *,
        person_id: int,
        user_id: int,
    ) -> ConversationRecord:
        row = conn.execute(
            """
            SELECT * FROM conversations
            WHERE person_id = ? AND status = 'active'
            ORDER BY id DESC LIMIT 1;
            """,
            (person_id,),
        ).fetchone()
        if row is not None:
            return self._to_conversation(row)

        cur = conn.execute(
            "INSERT INTO conversations (person_id, user_id, status) VALUES (?, ?, 'active');",
            (person_id, user_id),
        )
        created = conn.execute(
            "SELECT * FROM conversations WHERE id = ?;", (int(cur.lastrowid),)
        ).fetchone()
        assert created is not None
        return self._to_conversation(created)

    def append_message(
        self,
        conn: sqlite3.Connection,
        *,
        conversation_id: int,
        person_id: int,
        user_id: int | None,
        role: MessageRole,
        content: str,
        platform_message_id: str | None = None,
        reply_to_platform_message_id: str | None = None,
    ) -> MessageRecord:
        cur = conn.execute(
            """
            INSERT INTO messages (
                conversation_id, person_id, user_id, role, content,
                platform_message_id, reply_to_platform_message_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """,
            (
                conversation_id,
                person_id,
                user_id,
                role,
                content,
                platform_message_id,
                reply_to_platform_message_id,
            ),
        )
        conn.execute(
            """
            UPDATE conversations
            SET last_activity_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?;
            """,
            (conversation_id,),
        )
        row = conn.execute("SELECT * FROM messages WHERE id = ?;", (int(cur.lastrowid),)).fetchone()
        assert row is not None
        return MessageRecord(
            id=int(row["id"]),
            conversation_id=int(row["conversation_id"]),
            person_id=int(row["person_id"]),
            user_id=int(row["user_id"]) if row["user_id"] is not None else None,
            role=str(row["role"]),
            content=str(row["content"]),
            platform_message_id=str(row["platform_message_id"])
            if row["platform_message_id"] is not None
            else None,
            reply_to_platform_message_id=str(row["reply_to_platform_message_id"])
            if row["reply_to_platform_message_id"] is not None
            else None,
            created_at=str(row["created_at"]),
        )

    def list_messages_for_person(
        self,
        conn: sqlite3.Connection,
        *,
        person_id: int,
        limit: int = 50,
    ) -> list[MessageRecord]:
        rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE person_id = ?
            ORDER BY id ASC
            LIMIT ?;
            """,
            (person_id, limit),
        ).fetchall()
        return [
            MessageRecord(
                id=int(r["id"]),
                conversation_id=int(r["conversation_id"]),
                person_id=int(r["person_id"]),
                user_id=int(r["user_id"]) if r["user_id"] is not None else None,
                role=str(r["role"]),
                content=str(r["content"]),
                platform_message_id=str(r["platform_message_id"])
                if r["platform_message_id"] is not None
                else None,
                reply_to_platform_message_id=str(r["reply_to_platform_message_id"])
                if r["reply_to_platform_message_id"] is not None
                else None,
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    @staticmethod
    def _to_conversation(row: sqlite3.Row) -> ConversationRecord:
        return ConversationRecord(
            id=int(row["id"]),
            person_id=int(row["person_id"]),
            user_id=int(row["user_id"]),
            status=str(row["status"]),
            started_at=str(row["started_at"]),
            last_activity_at=str(row["last_activity_at"]),
            completed_at=str(row["completed_at"]) if row["completed_at"] is not None else None,
        )