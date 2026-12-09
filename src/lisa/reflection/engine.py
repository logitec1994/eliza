from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from lisa.database.connection import Database
from lisa.database.repositories.tasks_outbox import TaskOutboxRepository, TaskRecord
from lisa.llm.base import LLMError
from lisa.llm.router import LLMRouter
from lisa.memory.manager import ALLOWED_CATEGORIES, MemoryManager
from lisa.reflection.repository import ReflectionRepository

logger = logging.getLogger("lisa.reflection.engine")


class CandidateMemorySchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    content: str = Field(min_length=3)
    category: str = "fact"
    importance: int = Field(ge=1, le=5, default=3)
    confidence: float = Field(ge=0.0, le=1.0, default=0.7)
    reason: str | None = None


class ReflectionPayloadSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")

    conversation_summary: str = Field(min_length=1)
    memory_candidates: list[CandidateMemorySchema] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    unfinished_tasks: list[str] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    requires_attention: bool = False


def _parse_utc(ts: str) -> datetime:
    normalized = ts.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("No JSON object found in reflection output")
    parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Reflection output root must be a JSON object")
    return parsed


class ReflectionEngine:
    def __init__(
        self,
        *,
        db: Database,
        router: LLMRouter,
        memory_manager: MemoryManager,
        task_repo: TaskOutboxRepository | None = None,
        reflection_repo: ReflectionRepository | None = None,
        completion_mode: Literal["timeout", "manual"] = "timeout",
        idle_timeout_minutes: int = 30,
    ) -> None:
        self._db = db
        self._router = router
        self._memory = memory_manager
        self._task_repo = task_repo or TaskOutboxRepository()
        self._refl_repo = reflection_repo or ReflectionRepository()
        self._completion_mode = completion_mode
        self._idle_timeout_minutes = idle_timeout_minutes

    def _has_active_pending_question(self, conn: sqlite3.Connection, person_id: int) -> bool:
        row = conn.execute(
            """
            SELECT 1 FROM pending_questions
            WHERE person_id = ? AND status = 'pending'
            LIMIT 1;
            """,
            (person_id,),
        ).fetchone()
        return row is not None

    def _get_message_bounds(
        self, conn: sqlite3.Connection, conversation_id: int
    ) -> tuple[int, int, int] | None:
        row = conn.execute(
            """
            SELECT MIN(id) AS min_id, MAX(id) AS max_id, COUNT(*) AS cnt
            FROM messages
            WHERE conversation_id = ?;
            """,
            (conversation_id,),
        ).fetchone()
        if row is None or row["cnt"] == 0 or row["min_id"] is None or row["max_id"] is None:
            return None
        return int(row["min_id"]), int(row["max_id"]), int(row["cnt"])

    def sweep_idle_conversations(self, *, now: datetime | None = None) -> list[int]:
        """Completes idle conversations after timeout unless a pending_question is active."""
        if self._completion_mode != "timeout" or not self._router.is_role_enabled("reflection"):
            return []

        current_utc = now or datetime.now(UTC)
        cutoff = current_utc - timedelta(minutes=self._idle_timeout_minutes)
        completed_ids: list[int] = []

        with self._db.transaction() as conn:
            active_rows = conn.execute(
                "SELECT id, person_id, last_activity_at FROM conversations WHERE status = 'active';"
            ).fetchall()

            for row in active_rows:
                conv_id = int(row["id"])
                person_id = int(row["person_id"])
                last_act = _parse_utc(str(row["last_activity_at"]))
                if last_act > cutoff:
                    continue
                if self._has_active_pending_question(conn, person_id):
                    continue

                bounds = self._get_message_bounds(conn, conv_id)
                conn.execute(
                    """
                    UPDATE conversations
                    SET status = 'completed',
                        completed_at = ?
                    WHERE id = ?;
                    """,
                    (current_utc.isoformat(), conv_id),
                )
                completed_ids.append(conv_id)

                if bounds is not None:
                    min_id, max_id, _ = bounds
                    idem_key = f"reflection:conv:{conv_id}:range:{min_id}-{max_id}"
                    self._task_repo.enqueue_event(
                        conn,
                        event_id=f"evt:{idem_key}",
                        event_type="conversation.completed",
                        payload={
                            "conversation_id": conv_id,
                            "person_id": person_id,
                            "from_message_id": min_id,
                            "to_message_id": max_id,
                            "idempotency_key": idem_key,
                        },
                    )

        return completed_ids

    def schedule_reflection_for_conversation(
        self,
        *,
        conversation_id: int,
        person_id: int | None = None,
    ) -> tuple[TaskRecord, bool] | None:
        """Creates an idempotent reflection task in unified `tasks` table."""
        if not self._router.is_role_enabled("reflection"):
            return None

        with self._db.transaction() as conn:
            conv_row = conn.execute(
                "SELECT person_id FROM conversations WHERE id = ?;", (conversation_id,)
            ).fetchone()
            if conv_row is None:
                raise KeyError(f"Conversation {conversation_id} not found")
            resolved_person_id = person_id if person_id is not None else int(conv_row["person_id"])

            bounds = self._get_message_bounds(conn, conversation_id)
            if bounds is None:
                return None
            min_id, max_id, _ = bounds
            idem_key = f"reflection:conv:{conversation_id}:range:{min_id}-{max_id}"

            return self._task_repo.create_task(
                conn,
                task_type="reflection",
                title=f"Reflection for conversation #{conversation_id}",
                payload={
                    "conversation_id": conversation_id,
                    "person_id": resolved_person_id,
                    "from_message_id": min_id,
                    "to_message_id": max_id,
                    "idempotency_key": idem_key,
                },
                priority=4,
                idempotency_key=idem_key,
            )

    async def handle_conversation_completed_event(self, event: dict[str, Any]) -> None:
        payload = event.get("payload") or {}
        conv_id = int(payload["conversation_id"])
        person_id = int(payload["person_id"])
        self.schedule_reflection_for_conversation(conversation_id=conv_id, person_id=person_id)

    async def execute_reflection_task(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Worker handler for task_type='reflection'."""
        conv_id = int(payload["conversation_id"])
        person_id = int(payload["person_id"])
        from_msg_id = int(payload["from_message_id"])
        to_msg_id = int(payload["to_message_id"])
        idem_key = str(
            payload.get("idempotency_key")
            or f"reflection:conv:{conv_id}:range:{from_msg_id}-{to_msg_id}"
        )

        with self._db.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM reflection_results WHERE idempotency_key = ?;",
                (idem_key,),
            ).fetchone()
            if existing is not None:
                return json.loads(str(existing["result_json"]))

            task_row = conn.execute(
                "SELECT id FROM tasks WHERE idempotency_key = ?;", (idem_key,)
            ).fetchone()
            if task_row is None:
                raise KeyError(f"Reflection task with idempotency_key={idem_key} not found")
            task_id = int(task_row["id"])

            msg_rows = conn.execute(
                """
                SELECT role, content FROM messages
                WHERE conversation_id = ? AND id BETWEEN ? AND ?
                ORDER BY id ASC;
                """,
                (conv_id, from_msg_id, to_msg_id),
            ).fetchall()

        transcript = "\n".join(f"{r['role']}: {r['content']}" for r in msg_rows)
        instruction = (
            "Верни строго JSON без пояснений со структурой:\n"
            '{"conversation_summary": "...", '
            '"memory_candidates": [{"content": "...", '
            '"category": "fact|preference|profile|decision|project|routine|'
            'relationship|temporary", '
            '"importance": 3, "confidence": 0.7, "reason": "..."}], '
            '"contradictions": [], "unfinished_tasks": [], '
            '"observations": [], "requires_attention": false}'
        )
        validation_error: Exception | None = None
        validated: ReflectionPayloadSchema | None = None
        for _attempt in range(2):
            system_instruction = instruction
            if validation_error is not None:
                system_instruction += (
                    "\nYour previous response was invalid ("
                    f"{type(validation_error).__name__}). Re-analyze the same transcript and "
                    "return one syntactically valid JSON object matching the requested schema. "
                    "Do not add markdown or explanatory text."
                )
            llm_resp = await self._router.complete_role(
                "reflection",
                [
                    {"role": "system", "content": system_instruction},
                    {"role": "user", "content": f"Диалог:\n{transcript}"},
                ],
                temperature=0.0,
                max_tokens=1024,
            )
            if llm_resp is None:
                raise LLMError("ROLE_DISABLED", "Reflection role is disabled", retryable=False)
            try:
                raw_obj = _extract_json_object(llm_resp.content)
                validated = ReflectionPayloadSchema.model_validate(raw_obj)
                break
            except (ValueError, ValidationError) as exc:
                validation_error = exc

        if validated is None:
            raise LLMError(
                "INVALID_REFLECTION_OUTPUT",
                "Reflection model returned invalid JSON after one repair attempt",
                retryable=False,
            ) from validation_error

        for cand in validated.memory_candidates:
            category = cand.category if cand.category in ALLOWED_CATEGORIES else "fact"
            self._memory.propose_candidate(
                person_id=person_id,
                content=cand.content,
                category=category,
                source="reflection",
                scope="person",
                importance=cand.importance,
                confidence=cand.confidence,
                reason=cand.reason or f"reflection:conv:{conv_id}",
            )

        result_dict = validated.model_dump()
        with self._db.transaction() as conn:
            self._refl_repo.save_result(
                conn,
                task_id=task_id,
                conversation_id=conv_id,
                person_id=person_id,
                from_message_id=from_msg_id,
                to_message_id=to_msg_id,
                idempotency_key=idem_key,
                conversation_summary=validated.conversation_summary,
                result=result_dict,
                requires_attention=validated.requires_attention,
            )

        return result_dict