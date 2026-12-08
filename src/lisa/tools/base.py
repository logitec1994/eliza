from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from lisa.security.permissions import RiskLevel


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
    forbidden: bool = False
    required_args: tuple[str, ...] = ()
    timeout_seconds: float = 10.0

    @abstractmethod
    async def execute(self, arguments: dict[str, Any]) -> Any:
        raise NotImplementedError