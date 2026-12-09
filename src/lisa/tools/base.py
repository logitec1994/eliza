from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Any, Literal

from lisa.security.permissions import RiskLevel

ExecutionMode = Literal["sync", "background"]

def tool_ok(data: Any, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "ok": True,
        "data": data,
        "error": None,
        "metadata": metadata or {},
    }


def tool_err(
    code: str,
    message: str,
    *,
    retryable: bool = False,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "ok": False,
        "data": None,
        "error": {
            "code": code,
            "message": message,
            "retryable": retryable,
        },
        "metadata": metadata or {},
    }


class Tool(ABC):
    name: str
    description: str
    risk_level: RiskLevel = "LOW"
    execution_mode: ExecutionMode = "sync"
    task_type: str = "internal"
    forbidden: bool = False
    required_args: tuple[str, ...] = ()
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {},
        "additionalProperties": True,
    }
    timeout_seconds: float = 10.0

    def to_openai_schema(self) -> dict[str, Any]:
        schema = dict(self.parameters_schema)
        if self.required_args and "required" not in schema:
            schema["required"] = list(self.required_args)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": schema,
            },
        }

    def confirmation_summary(self, arguments: dict[str, Any]) -> str:
        return (
            f"{self.description}. Arguments: "
            f"{json.dumps(arguments, ensure_ascii=False, sort_keys=True)}"
        )

    @abstractmethod
    async def execute(self, arguments: dict[str, Any]) -> Any:
        raise NotImplementedError
