import json
from pathlib import Path
from typing import Any

from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.dialogue.context_builder import ContextBuilder
from lisa.dialogue.manager import DialogueManager
from lisa.llm.base import LLMChatResponse, LLMProvider, TokenUsage
from lisa.tasks.manager import TaskManager
from lisa.tools.base import Tool
from lisa.tools.router import ToolRegistry, ToolRouter, UtcTimeTool


class SlowReportTool(Tool):
    name = "generate_report"
    description = "Generates report in background"
    risk_level = "LOW"
    execution_mode = "background"
    task_type = "internal"
    required_args = ("topic",)
    parameters_schema = {
        "type": "object",
        "properties": {
            "topic": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50},
        },
        "additionalProperties": False,
    }

    async def execute(self, arguments: dict[str, Any]) -> Any:
        return {"report": arguments["topic"]}


class ToolCallingLLM(LLMProvider):
    def __init__(self) -> None:
        self.turn = 0

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        role: str = "deep",
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMChatResponse:
        self.turn += 1
        if self.turn == 1:
            return LLMChatResponse(
                content="",
                model="gemma-local",
                usage=TokenUsage(prompt_tokens=10, completion_tokens=8, total_tokens=18),
                tool_calls=[
                    {
                        "id": "tc-1",
                        "type": "function",
                        "function": {"name": "get_current_time", "arguments": "{}"},
                    }
                ],
            )
        tool_msg = next((m for m in messages if m.get("role") == "tool"), None)
        assert tool_msg is not None
        parsed = json.loads(tool_msg["content"])
        assert parsed["ok"] is True
        return LLMChatResponse(
            content=f"Текущее время: {parsed['data']['utc_now']}",
            model="gemma-local",
            usage=TokenUsage(prompt_tokens=20, completion_tokens=10, total_tokens=30),
        )

    async def stream(self, messages: list[dict[str, Any]], **kwargs: Any):
        yield ""

    async def health_check(self) -> bool:
        return True


async def test_schema_validation_background_routing_and_tool_loop(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    tm = TaskManager(db)
    registry = ToolRegistry()
    registry.register(UtcTimeTool())
    registry.register(SlowReportTool())
    router = ToolRouter(registry, task_manager=tm)

    # Type mismatch & extra property rejected
    bad_args = await router.call("generate_report", {"topic": "SQLite", "limit": "5", "extra": 1})
    assert bad_args["ok"] is False
    assert bad_args["error"]["code"] == "INVALID_ARGUMENTS"

    # Background tool enqueues task and returns task_id immediately
    bg = await router.call("generate_report", {"topic": "SQLite", "limit": 5})
    assert bg["ok"] is True
    assert bg["metadata"]["execution_mode"] == "background"
    assert isinstance(bg["data"]["task_id"], int)

    # Full tool_calls loop through DialogueManager
    dialogue = DialogueManager(
        db=db,
        llm=ToolCallingLLM(),
        context_builder=ContextBuilder(),
        tool_router=router,
    )
    res = await dialogue.handle_message(
        platform="telegram", external_user_id="777", text="Который час?"
    )
    assert res.llm_ok is True
    assert "Текущее время:" in res.reply_text