from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
import sqlite3
from typing import Any
import uuid

from lisa.agents.base import AgentAdapter, AgentTurnResult
from lisa.database.connection import Database
from lisa.database.repositories.tasks_outbox import TaskOutboxRepository
from lisa.tasks.manager import TaskManager

logger = logging.getLogger("lisa.agents.manager")


class DelegationManager:
    def __init__(
        self,
        *,
        db: Database,
        task_manager: TaskManager | None = None,
        task_repo: TaskOutboxRepository | None = None,
        pending_question_ttl_hours: float = 24.0,
    ) -> None:
        self._db = db
        self._task_repo = task_repo or TaskOutboxRepository()
        self._tasks = task_manager or TaskManager(db, self._task_repo)
        self._ttl_hours = pending_question_ttl_hours
        self._adapters: dict[str, AgentAdapter] = {}

    def register_adapter(self, adapter: AgentAdapter) -> None:
        self._adapters[adapter.name] = adapter

    def _create_pending_question(
        self,
        conn: sqlite3.Connection,
        *,
        person_id: int,
        conversation_id: int | None,
        task_id: int,
        session_id: int,
        question_text: str,
        platform_message_id: str | None = None,
    ) -> int:
        expires_at = (
            datetime.now(timezone.utc) + timedelta(hours=self._ttl_hours)
        ).isoformat()
        cur = conn.execute(
            """
            INSERT INTO pending_questions (
                person_id, conversation_id, task_id, session_id,
                question_text, question_type, context_json,
                platform_message_id, status, expires_at
            ) VALUES (?, ?, ?, ?, ?, 'delegation_clarification', ?, ?, 'pending', ?);
            """,
            (
                person_id,
                conversation_id,
                task_id,
                session_id,
                question_text,
                json.dumps({"session_id": session_id, "task_id": task_id}, ensure_ascii=False),
                platform_message_id,
                expires_at,
            ),
        )
        return int(cur.lastrowid)

    def _apply_turn_result(
        self,
        *,
        session_id: int,
        task_id: int,
        person_id: int,
        conversation_id: int | None,
        turn: AgentTurnResult,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        merged_ctx = dict(context)
        merged_ctx.update(turn.output or {})

        with self._db.transaction() as conn:
            if turn.status == "waiting_user":
                q_text = turn.question_text or "Уточните детали для продолжения задачи."
                q_id = self._create_pending_question(
                    conn,
                    person_id=person_id,
                    conversation_id=conversation_id,
                    task_id=task_id,
                    session_id=session_id,
                    question_text=q_text,
                )
                conn.execute(
                    """
                    UPDATE agent_sessions
                    SET state = 'WAITING_USER',
                        external_session_id = COALESCE(?, external_session_id),
                        last_question_id = ?,
                        context_json = ?,
                        updated_at = ?
                    WHERE id = ?;
                    """,
                    (
                        turn.external_session_id,
                        q_id,
                        json.dumps(merged_ctx, ensure_ascii=False),
                        now_iso,
                        session_id,
                    ),
                )
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'waiting_user',
                        locked_by = NULL,
                        locked_until = NULL
                    WHERE id = ?;
                    """,
                    (task_id,),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'running', 'waiting_user', ?);
                    """,
                    (task_id, f"pending_question:{q_id}"),
                )
                return {
                    "status": "waiting_user",
                    "session_id": session_id,
                    "question_id": q_id,
                    "question_text": q_text,
                }

            if turn.status == "completed":
                conn.execute(
                    """
                    UPDATE agent_sessions
                    SET state = 'COMPLETED',
                        external_session_id = COALESCE(?, external_session_id),
                        context_json = ?,
                        result_json = ?,
                        updated_at = ?
                    WHERE id = ?;
                    """,
                    (
                        turn.external_session_id,
                        json.dumps(merged_ctx, ensure_ascii=False),
                        json.dumps(turn.output, ensure_ascii=False),
                        now_iso,
                        session_id,
                    ),
                )
                conn.execute(
                    """
                    UPDATE tasks
                    SET status = 'completed',
                        result_json = ?,
                        locked_by = NULL,
                        locked_until = NULL,
                        completed_at = ?
                    WHERE id = ?;
                    """,
                    (json.dumps(turn.output, ensure_ascii=False), now_iso, task_id),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'running', 'completed', 'delegated_session_completed');
                    """,
                    (task_id,),
                )
                return {"status": "completed", "session_id": session_id, "output": turn.output}

            err_msg = turn.error_message or "Delegated agent failed"
            conn.execute(
                """
                UPDATE agent_sessions
                SET state = 'FAILED',
                    context_json = ?,
                    updated_at = ?
                WHERE id = ?;
                """,
                (json.dumps(merged_ctx, ensure_ascii=False), now_iso, session_id),
            )
            conn.execute(
                """
                UPDATE tasks
                SET status = 'failed',
                    last_error = ?,
                    locked_by = NULL,
                    locked_until = NULL,
                    completed_at = ?
                WHERE id = ?;
                """,
                (err_msg, now_iso, task_id),
            )
            conn.execute(
                """
                INSERT INTO task_events (task_id, from_status, to_status, reason)
                VALUES (?, 'running', 'failed', ?);
                """,
                (task_id, err_msg),
            )
            return {"status": "failed", "session_id": session_id, "error": err_msg}

    async def start_delegated_task(
        self,
        *,
        person_id: int,
        conversation_id: int | None,
        adapter_name: str,
        title: str,
        prompt: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        adapter = self._adapters.get(adapter_name)
        if adapter is None:
            raise KeyError(f"Adapter '{adapter_name}' is not registered")

        ctx = dict(context or {})
        session_key = f"sess-{uuid.uuid4().hex[:12]}"

        task, _ = self._tasks.enqueue(
            task_type="delegated",
            title=title,
            payload={
                "adapter_name": adapter_name,
                "session_key": session_key,
                "prompt": prompt,
            },
            priority=2,
        )

        with self._db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_sessions (
                    session_key, task_id, person_id, adapter_name, state, context_json
                ) VALUES (?, ?, ?, ?, 'RUNNING', ?);
                """,
                (
                    session_key,
                    task.id,
                    person_id,
                    adapter_name,
                    json.dumps(ctx, ensure_ascii=False),
                ),
            )
            session_id = int(cur.lastrowid)
            conn.execute(
                "UPDATE tasks SET status = 'running', started_at = ? WHERE id = ?;",
                (datetime.now(timezone.utc).isoformat(), task.id),
            )
            conn.execute(
                """
                INSERT INTO task_events (task_id, from_status, to_status, reason)
                VALUES (?, 'pending', 'running', ?);
                """,
                (task.id, f"started_session:{session_key}"),
            )

        turn = await adapter.start_session(
            session_key=session_key,
            prompt=prompt,
            context=ctx,
        )
        return self._apply_turn_result(
            session_id=session_id,
            task_id=task.id,
            person_id=person_id,
            conversation_id=conversation_id,
            turn=turn,
            context=ctx,
        )

    async def handle_user_reply(
        self,
        *,
        person_id: int,
        reply_text: str,
        reply_to_platform_message_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Resolves pending question for user and resumes WAITING_USER agent session."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._db.transaction() as conn:
            if reply_to_platform_message_id:
                q_row = conn.execute(
                    """
                    SELECT * FROM pending_questions
                    WHERE person_id = ?
                      AND status = 'pending'
                      AND platform_message_id = ?
                      AND (expires_at IS NULL OR expires_at > ?)
                    ORDER BY id DESC
                    LIMIT 1;
                    """,
                    (person_id, reply_to_platform_message_id, now_iso),
                ).fetchone()
            else:
                q_row = None

            if q_row is None:
                q_row = conn.execute(
                    """
                    SELECT * FROM pending_questions
                    WHERE person_id = ?
                      AND status = 'pending'
                      AND (expires_at IS NULL OR expires_at > ?)
                    ORDER BY id DESC
                    LIMIT 1;
                    """,
                    (person_id, now_iso),
                ).fetchone()

            if q_row is None or q_row["session_id"] is None:
                return None

            q_id = int(q_row["id"])
            session_id = int(q_row["session_id"])
            task_id = int(q_row["task_id"]) if q_row["task_id"] is not None else 0
            conv_id = (
                int(q_row["conversation_id"])
                if q_row["conversation_id"] is not None
                else None
            )

            sess_row = conn.execute(
                "SELECT * FROM agent_sessions WHERE id = ? AND state = 'WAITING_USER';",
                (session_id,),
            ).fetchone()
            if sess_row is None:
                return None

            conn.execute(
                """
                UPDATE pending_questions
                SET status = 'answered',
                    answered_at = ?,
                    answer_text = ?
                WHERE id = ?;
                """,
                (now_iso, reply_text, q_id),
            )
            conn.execute(
                """
                UPDATE agent_sessions
                SET state = 'RUNNING', updated_at = ?
                WHERE id = ?;
                """,
                (now_iso, session_id),
            )
            if task_id:
                conn.execute(
                    "UPDATE tasks SET status = 'running' WHERE id = ?;",
                    (task_id,),
                )
                conn.execute(
                    """
                    INSERT INTO task_events (task_id, from_status, to_status, reason)
                    VALUES (?, 'waiting_user', 'running', ?);
                    """,
                    (task_id, f"user_replied_question:{q_id}"),
                )

            session_key = str(sess_row["session_key"])
            ext_session_id = (
                str(sess_row["external_session_id"])
                if sess_row["external_session_id"] is not None
                else None
            )
            adapter_name = str(sess_row["adapter_name"])
            ctx = json.loads(str(sess_row["context_json"] or "{}"))

        adapter = self._adapters.get(adapter_name)
        if adapter is None:
            raise KeyError(f"Adapter '{adapter_name}' is not registered")

        ctx["last_user_reply"] = reply_text
        turn = await adapter.send_user_reply(
            session_key=session_key,
            external_session_id=ext_session_id,
            reply_text=reply_text,
            context=ctx,
        )
        return self._apply_turn_result(
            session_id=session_id,
            task_id=task_id,
            person_id=person_id,
            conversation_id=conv_id,
            turn=turn,
            context=ctx,
        )

    def recover_sessions(self) -> int:
        """Restores RUNNING sessions/tasks left in-flight across a process restart."""
        now_iso = datetime.now(timezone.utc).isoformat()
        restored = 0
        with self._db.transaction() as conn:
            rows = conn.execute(
                "SELECT id, task_id FROM agent_sessions WHERE state = 'RUNNING';"
            ).fetchall()
            for r in rows:
                sid = int(r["id"])
                tid = r["task_id"]
                conn.execute(
                    "UPDATE agent_sessions SET updated_at = ? WHERE id = ?;",
                    (now_iso, sid),
                )
                if tid is not None:
                    conn.execute(
                        """
                        UPDATE tasks
                        SET status = 'pending', locked_by = NULL, locked_until = NULL
                        WHERE id = ? AND status = 'running';
                        """,
                        (int(tid),),
                    )
                    conn.execute(
                        """
                        INSERT INTO task_events (task_id, from_status, to_status, reason)
                        VALUES (?, 'running', 'pending', 'delegated_session_restored_after_restart');
                        """,
                        (int(tid),),
                    )
                restored += 1
        return restored