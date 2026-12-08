from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from lisa.agents.base import AgentAdapter, AgentTurnResult

MCPInvoker = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class MCPAdapter(AgentAdapter):
    """Adapter bridging Lisa delegation flows with an MCP client/tool runner."""

    name = "mcp"

    def __init__(
        self,
        *,
        tool_name: str = "agent_step",
        invoker: MCPInvoker | None = None,
    ) -> None:
        self._tool_name = tool_name
        self._invoker = invoker

    async def start_session(
        self,
        *,
        session_key: str,
        prompt: str,
        context: dict[str, Any],
    ) -> AgentTurnResult:
        if self._invoker is None:
            return AgentTurnResult(
                status="failed",
                external_session_id=session_key,
                error_message="MCP invoker is not configured",
            )
        raw = await self._invoker(
            self._tool_name,
            {
                "action": "start",
                "session_key": session_key,
                "prompt": prompt,
                "context": context,
            },
        )
        return self._parse_response(session_key, raw)

    async def send_user_reply(
        self,
        *,
        session_key: str,
        external_session_id: str | None,
        reply_text: str,
        context: dict[str, Any],
    ) -> AgentTurnResult:
        if self._invoker is None:
            return AgentTurnResult(
                status="failed",
                external_session_id=external_session_id or session_key,
                error_message="MCP invoker is not configured",
            )
        ext_id = external_session_id or session_key
        raw = await self._invoker(
            self._tool_name,
            {
                "action": "reply",
                "session_key": session_key,
                "external_session_id": ext_id,
                "reply_text": reply_text,
                "context": context,
            },
        )
        return self._parse_response(ext_id, raw)

    async def cancel_session(
        self,
        *,
        session_key: str,
        external_session_id: str | None,
    ) -> None:
        if self._invoker is None:
            return
        await self._invoker(
            self._tool_name,
            {
                "action": "cancel",
                "session_key": session_key,
                "external_session_id": external_session_id or session_key,
            },
        )

    def _parse_response(self, default_ext_id: str, raw: dict[str, Any]) -> AgentTurnResult:
        ext_id = str(raw.get("external_session_id") or default_ext_id)
        if raw.get("needs_user_input") is True or raw.get("status") == "waiting_user":
            question = str(raw.get("question_text") or "Требуется уточнение от пользователя")
            return AgentTurnResult(
                status="waiting_user",
                external_session_id=ext_id,
                question_text=question,
                output=raw.get("output") if isinstance(raw.get("output"), dict) else {},
            )
        if raw.get("ok") is False or raw.get("status") == "failed":
            return AgentTurnResult(
                status="failed",
                external_session_id=ext_id,
                error_message=str(raw.get("error") or "MCP agent failed"),
            )
        output = raw.get("output") if isinstance(raw.get("output"), dict) else raw
        return AgentTurnResult(
            status="completed",
            external_session_id=ext_id,
            output=output,
        )