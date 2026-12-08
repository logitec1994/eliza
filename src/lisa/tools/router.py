from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import time
from typing import Any
import uuid

from lisa.security.permissions import PermissionManager
from lisa.tools.base import Tool, tool_err, tool_ok

logger = logging.getLogger("lisa.tools.router")


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)


class ToolRouter:
    def __init__(
        self,
        registry: ToolRegistry,
        permissions: PermissionManager | None = None,
    ) -> None:
        self._registry = registry
        self._permissions = permissions or PermissionManager()

    async def call(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        explicit_user_command: bool = False,
        approved: bool = False,
    ) -> dict[str, Any]:
        call_id = str(uuid.uuid4())
        started = time.monotonic()
        args = arguments if isinstance(arguments, dict) else {}

        tool = self._registry.get(tool_name)
        if tool is None:
            return tool_err(
                "TOOL_NOT_FOUND",
                f"Unknown tool: {tool_name}",
                retryable=False,
                metadata={"tool": tool_name, "call_id": call_id, "duration_ms": 0},
            )

        missing = [k for k in tool.required_args if k not in args]
        if missing:
            duration_ms = int((time.monotonic() - started) * 1000)
            return tool_err(
                "INVALID_ARGUMENTS",
                f"Missing required arguments: {', '.join(missing)}",
                retryable=False,
                metadata={"tool": tool.name, "call_id": call_id, "duration_ms": duration_ms},
            )

        decision = self._permissions.evaluate(
            risk_level=tool.risk_level,
            explicit_user_command=explicit_user_command,
            forbidden=tool.forbidden,
        )
        if not decision.allowed and not approved:
            duration_ms = int((time.monotonic() - started) * 1000)
            code = "ACTION_FORBIDDEN" if tool.forbidden else "CONFIRMATION_REQUIRED"
            return tool_err(
                code,
                decision.reason,
                retryable=False,
                metadata={
                    "tool": tool.name,
                    "call_id": call_id,
                    "duration_ms": duration_ms,
                    "requires_confirmation": decision.requires_confirmation,
                },
            )

        try:
            result = await asyncio.wait_for(tool.execute(args), timeout=tool.timeout_seconds)
            duration_ms = int((time.monotonic() - started) * 1000)
            return tool_ok(
                result,
                metadata={"tool": tool.name, "call_id": call_id, "duration_ms": duration_ms},
            )
        except TimeoutError:
            duration_ms = int((time.monotonic() - started) * 1000)
            logger.warning(
                "Tool timed out",
                extra={
                    "component": "tool_router",
                    "event_type": "tool.timeout",
                    "error": tool.name,
                },
            )
            return tool_err(
                "TOOL_TIMEOUT",
                "Инструмент не завершился за отведённое время",
                retryable=True,
                metadata={"tool": tool.name, "call_id": call_id, "duration_ms": duration_ms},
            )
        except Exception as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            logger.error(
                "Tool execution failed",
                exc_info=exc,
                extra={
                    "component": "tool_router",
                    "event_type": "tool.error",
                    "error": type(exc).__name__,
                },
            )
            return tool_err(
                "TOOL_EXECUTION_ERROR",
                "Ошибка при выполнении инструмента",
                retryable=False,
                metadata={"tool": tool.name, "call_id": call_id, "duration_ms": duration_ms},
            )


class UtcTimeTool(Tool):
    name = "get_current_time"
    description = "Returns current UTC ISO timestamp"
    risk_level = "LOW"

    async def execute(self, arguments: dict[str, Any]) -> dict[str, str]:
        return {"utc_now": datetime.now(timezone.utc).isoformat()}