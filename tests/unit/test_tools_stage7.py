import json
from pathlib import Path
from typing import Any

from lisa.bot.main import create_tool_registry
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.dialogue.context_builder import ContextBuilder
from lisa.dialogue.manager import DialogueManager
from lisa.llm.base import LLMChatResponse, LLMProvider, TokenUsage
from lisa.tasks.manager import TaskManager
from lisa.tasks.worker import TaskWorker
from lisa.tools.background_demo import BackgroundDemoTool
from lisa.tools.base import Tool
from lisa.tools.confirmation_demo import ConfirmationDemoTool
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
        self.tools_seen: list[list[dict[str, Any]]] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        role: str = "deep",
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMChatResponse:
        self.tools_seen.append(tools or [])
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
    registry.register(UtcTimeTool(), agent_id="assistant")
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
    worker = TaskWorker(db=db, worker_id="tool-worker")
    worker.register_handler("internal", router.execute_background_task)
    assert await worker.run_once_async() is True
    assert tm.get_task(bg["data"]["task_id"]).status == "completed"

    # Full tool_calls loop through DialogueManager
    llm = ToolCallingLLM()
    dialogue = DialogueManager(
        db=db,
        llm=llm,
        context_builder=ContextBuilder(),
        tool_router=router,
        agent_id="assistant",
    )
    res = await dialogue.handle_message(
        platform="telegram", external_user_id="777", text="Который час?"
    )
    assert res.llm_ok is True
    assert "Текущее время:" in res.reply_text
    assert llm.tools_seen[0][0]["function"]["name"] == "get_current_time"


class AgentProbeTool(Tool):
    name = "agent_probe"
    description = "Returns the owning agent"
    risk_level = "LOW"

    def __init__(self, owner: str) -> None:
        self.owner = owner

    async def execute(self, arguments: dict[str, Any]) -> Any:
        return {"owner": self.owner}


def test_confirmation_demo_tool_is_opt_in() -> None:
    default_registry = create_tool_registry()
    assert default_registry.get("confirmation_demo") is None
    assert default_registry.get("background_demo") is None

    demo_registry = create_tool_registry(
        enable_confirmation_demo=True,
        enable_background_demo=True,
    )
    assert demo_registry.get("confirmation_demo", agent_id="lisa") is not None
    assert demo_registry.get("confirmation_demo", agent_id="research") is None
    assert demo_registry.get("background_demo", agent_id="lisa") is not None


async def test_background_demo_completes_without_external_side_effects() -> None:
    result = await BackgroundDemoTool().execute({"note": "manual test"})
    assert result["result"] == "Background demo completed: manual test"


async def test_confirmation_demo_has_no_external_side_effects() -> None:
    tool = ConfirmationDemoTool()
    assert tool.risk_level == "HIGH"
    result = await tool.execute({"note": "manual test"})
    assert "no external action" in result["result"].lower()


async def test_tool_registry_isolates_tools_by_agent() -> None:
    registry = ToolRegistry()
    registry.register(AgentProbeTool("research"), agent_id="research")
    registry.register(UtcTimeTool(), agent_id="assistant")
    router = ToolRouter(registry)

    research_schemas = router.openai_schemas(agent_id="research")
    assert [schema["function"]["name"] for schema in research_schemas] == ["agent_probe"]
    assert router.openai_schemas(agent_id="assistant")[0]["function"]["name"] == "get_current_time"

    probe = await router.call("agent_probe", agent_id="research")
    assert probe["ok"] is True
    assert probe["data"] == {"owner": "research"}

    result = await router.call("get_current_time", agent_id="research")
    assert result["error"]["code"] == "TOOL_NOT_FOUND"
    assert result["metadata"]["agent_id"] == "research"
