from pathlib import Path
from typing import Any

from datetime import datetime, timezone

from lisa.agents.base import AgentAdapter, AgentTurnResult
from lisa.agents.manager import DelegationManager
from lisa.agents.mcp_adapter import MCPAdapter
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.database.repositories.identity import IdentityRepository


class TwoStepClarifyingAdapter(AgentAdapter):
    name = "clarify_agent"

    async def start_session(
        self, *, session_key: str, prompt: str, context: dict[str, Any]
    ) -> AgentTurnResult:
        return AgentTurnResult(
            status="waiting_user",
            external_session_id=f"ext-{session_key}",
            question_text="Какую ветку использовать: main или dev?",
        )

    async def send_user_reply(
        self,
        *,
        session_key: str,
        external_session_id: str | None,
        reply_text: str,
        context: dict[str, Any],
    ) -> AgentTurnResult:
        return AgentTurnResult(
            status="completed",
            external_session_id=external_session_id,
            output={"branch": reply_text.strip(), "applied": True},
        )

    async def cancel_session(
        self, *, session_key: str, external_session_id: str | None
    ) -> None:
        return None


async def test_waiting_user_reply_mcp_adapter_and_restart_recovery(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    ident = IdentityRepository()
    with db.transaction() as conn:
        person, _ = ident.get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="900", display_name="Alex"
        )

    mgr = DelegationManager(db=db)
    mgr.register_adapter(TwoStepClarifyingAdapter())

    async def fake_mcp_call(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        assert tool_name == "mcp_runner"
        if args["action"] == "start":
            return {"status": "completed", "output": {"mcp_ok": True, "prompt": args["prompt"]}}
        return {"ok": True}

    mgr.register_adapter(MCPAdapter(tool_name="mcp_runner", invoker=fake_mcp_call))

    now_iso = datetime.now(timezone.utc).isoformat()
    ident = IdentityRepository()
    with db.transaction() as conn:
        person, _ = ident.get_or_create_for_external_user(
            conn, platform="telegram", external_user_id="900", display_name="Alex"
        )
        user_row = conn.execute("SELECT id FROM users ORDER BY id LIMIT 1;").fetchone()
        if user_row is not None:
            user_id = int(user_row["id"])
        else:
            user_id = int(
                conn.execute(
                    "INSERT INTO users (person_id, platform, external_user_id, display_name) VALUES (?, 'telegram', '900', 'Alex') RETURNING id;",
                    (person.id,),
                ).fetchone()["id"]
            )
        conv_row = conn.execute(
            """
            INSERT INTO conversations (person_id, user_id, status, started_at, last_activity_at)
            VALUES (?, ?, 'active', ?, ?)
            RETURNING id;
            """,
            (person.id, user_id, now_iso, now_iso),
        ).fetchone()
        conversation_id = int(conv_row["id"])

    # 1. Delegated flow enters WAITING_USER and creates pending_question
    res1 = await mgr.start_delegated_task(
            person_id=person.id,
            conversation_id=conversation_id,
            adapter_name="clarify_agent",
            title="Deploy config",
            prompt="Обнови конфиг",
    )
    assert res1["status"] == "waiting_user"
    assert "ветку" in res1["question_text"]

    # Simulate crash while another session is RUNNING -> recover_sessions restores it
    with db.transaction() as conn:
        t_row = conn.execute(
            "INSERT INTO tasks (task_type, title, payload_json, status) VALUES ('delegated', 'Inflight', '{}', 'running') RETURNING id;"
        ).fetchone()
        conn.execute(
            "INSERT INTO agent_sessions (session_key, task_id, person_id, adapter_name, state) VALUES ('sess-inflight', ?, ?, 'mcp', 'RUNNING');",
            (int(t_row["id"]), person.id),
        )
    assert mgr.recover_sessions() == 1

    # 2. User answers pending question -> completes WAITING_USER session
    res2 = await mgr.handle_user_reply(person_id=person.id, reply_text="dev")
    assert res2 is not None
    assert res2["status"] == "completed"
    assert res2["output"]["branch"] == "dev"

    # 3. MCP adapter flow completes cleanly
    res3 = await mgr.start_delegated_task(
        person_id=person.id,
        conversation_id=None,
        adapter_name="mcp",
        title="MCP check",
        prompt="Check health",
    )
    assert res3["status"] == "completed"
    assert res3["output"]["mcp_ok"] is True