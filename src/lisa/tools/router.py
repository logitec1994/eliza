from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from lisa.observability.audit import AuditLogger
from lisa.security.confirmations import ConfirmationManager
from lisa.security.permissions import PermissionManager, PolicyDecision
from lisa.tasks.manager import TaskManager
from lisa.tools.base import Tool, tool_err, tool_ok

logger = logging.getLogger("lisa.tools.router")

def _matches_json_type(value: Any, expected_type: str) -> bool:
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "object":
        return isinstance(value, dict)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "null":
        return value is None
    return True


def validate_arguments(tool: Tool, arguments: dict[str, Any]) -> str | None:
    schema = tool.parameters_schema or {}
    required = set(tool.required_args)
    if isinstance(schema.get("required"), list):
        required.update(str(x) for x in schema["required"])

    for req_key in sorted(required):
        if req_key not in arguments or arguments[req_key] is None:
            return f"Missing required argument: {req_key}"

    props = schema.get("properties")
    if isinstance(props, dict):
        if schema.get("additionalProperties") is False:
            extra_keys = sorted(set(arguments.keys()) - set(props.keys()))
            if extra_keys:
                return f"Unexpected arguments: {', '.join(extra_keys)}"

        for key, val in arguments.items():
            prop_schema = props.get(key)
            if not isinstance(prop_schema, dict):
                continue
            expected_type = prop_schema.get("type")
            if isinstance(expected_type, str) and not _matches_json_type(val, expected_type):
                return f"Argument '{key}' must have type '{expected_type}'"
            if "enum" in prop_schema and isinstance(prop_schema["enum"], list):
                if val not in prop_schema["enum"]:
                    return f"Argument '{key}' must be one of {prop_schema['enum']}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                if "minimum" in prop_schema and val < prop_schema["minimum"]:
                    return f"Argument '{key}' must be >= {prop_schema['minimum']}"
                if "maximum" in prop_schema and val > prop_schema["maximum"]:
                    return f"Argument '{key}' must be <= {prop_schema['maximum']}"

    return None


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [tool.to_openai_schema() for tool in self._tools.values()]


class ToolRouter:
    def __init__(
        self,
        registry: ToolRegistry,
        permissions: PermissionManager | None = None,
        task_manager: TaskManager | None = None,
        confirmation_manager: ConfirmationManager | None = None,
        audit_logger: AuditLogger | None = None,
    ) -> None:
        self._registry = registry
        self._permissions = permissions or PermissionManager()
        self._task_manager = task_manager
        self._confirmations = confirmation_manager
        self._audit = audit_logger

    async def call(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        explicit_user_command: bool = False,
        person_id: int | None = None,
        confirmation_id: int | None = None,
        idempotency_key: str | None = None,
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

        validation_err = validate_arguments(tool, args)
        if validation_err is not None:
            duration_ms = int((time.monotonic() - started) * 1000)
            return tool_err(
                "INVALID_ARGUMENTS",
                validation_err,
                retryable=False,
                metadata={"tool": tool.name, "call_id": call_id, "duration_ms": duration_ms},
            )

        decision = self._permissions.evaluate(
            risk_level=tool.risk_level,
            explicit_user_command=explicit_user_command,
            forbidden=tool.forbidden,
        )
        if self._audit is not None:
            self._audit.record(
                action="tool.permission_allowed" if decision.allowed else "tool.permission_denied",
                actor_type="person" if person_id is not None else "system",
                person_id=person_id,
                entity_type="tool",
                entity_id=tool.name,
                details={
                    "risk_level": tool.risk_level,
                    "reason": decision.reason,
                    "requires_confirmation": decision.requires_confirmation,
                },
            )
        if not decision.allowed:
            duration_ms = int((time.monotonic() - started) * 1000)
            confirmation_metadata: dict[str, Any] = {}
            if tool.forbidden:
                code = "ACTION_FORBIDDEN"
            elif (
                confirmation_id is not None
                and person_id is not None
                and self._confirmations is not None
            ):
                confirmation = self._confirmations.consume_approved(
                    confirmation_id=confirmation_id,
                    person_id=person_id,
                    action_type=tool.name,
                    payload=args,
                )
                if (
                    confirmation.status == "approved"
                    and confirmation.action_type == tool.name
                    and confirmation.payload == args
                ):
                    decision = PolicyDecision(True, False, "Action confirmed by its owner")
                    code = ""
                else:
                    code = "CONFIRMATION_INVALID"
            elif decision.requires_confirmation:
                code = "CONFIRMATION_REQUIRED"
                if person_id is not None and self._confirmations is not None:
                    pending_id = self._confirmations.request(
                        person_id=person_id,
                        action_type=tool.name,
                        risk_level=tool.risk_level,
                        summary=f"Execute tool {tool.name} with the requested arguments",
                        payload=args,
                    )
                    confirmation_metadata["confirmation_id"] = pending_id
            else:
                code = "ACTION_FORBIDDEN"

            if code:
                return tool_err(
                    code,
                    decision.reason,
                    retryable=False,
                    metadata={
                        "tool": tool.name,
                        "call_id": call_id,
                        "duration_ms": duration_ms,
                        "requires_confirmation": decision.requires_confirmation,
                        **confirmation_metadata,
                    },
                )

        if tool.execution_mode == "background":
            if self._task_manager is None:
                duration_ms = int((time.monotonic() - started) * 1000)
                return tool_err(
                    "TASK_MANAGER_UNAVAILABLE",
                    "Background execution requires TaskManager",
                    retryable=False,
                    metadata={"tool": tool.name, "call_id": call_id, "duration_ms": duration_ms},
                )
            task, created = self._task_manager.enqueue(
                task_type=tool.task_type,
                title=f"Tool: {tool.name}",
                payload={"tool_name": tool.name, "arguments": args},
                idempotency_key=idempotency_key,
            )
            duration_ms = int((time.monotonic() - started) * 1000)
            return tool_ok(
                {
                    "task_id": task.id,
                    "status": task.status,
                    "created": created,
                },
                metadata={
                    "tool": tool.name,
                    "call_id": call_id,
                    "execution_mode": "background",
                    "duration_ms": duration_ms,
                },
            )

        try:
            result = await asyncio.wait_for(tool.execute(args), timeout=tool.timeout_seconds)
            duration_ms = int((time.monotonic() - started) * 1000)
            return tool_ok(
                result,
                metadata={
                    "tool": tool.name,
                    "call_id": call_id,
                    "execution_mode": "sync",
                    "duration_ms": duration_ms,
                },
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
    execution_mode = "sync"

    async def execute(self, arguments: dict[str, Any]) -> dict[str, str]:
        return {"utc_now": datetime.now(UTC).isoformat()}