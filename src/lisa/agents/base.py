from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

AgentTurnStatus = Literal["completed", "waiting_user", "failed"]


@dataclass(frozen=True)
class AgentTurnResult:
    status: AgentTurnStatus
    external_session_id: str | None = None
    output: dict[str, Any] = field(default_factory=dict)
    question_text: str | None = None
    error_message: str | None = None


class AgentAdapter(ABC):
    name: str

    @abstractmethod
    async def start_session(
        self,
        *,
        session_key: str,
        prompt: str,
        context: dict[str, Any],
    ) -> AgentTurnResult:
        raise NotImplementedError

    @abstractmethod
    async def send_user_reply(
        self,
        *,
        session_key: str,
        external_session_id: str | None,
        reply_text: str,
        context: dict[str, Any],
    ) -> AgentTurnResult:
        raise NotImplementedError

    @abstractmethod
    async def cancel_session(
        self,
        *,
        session_key: str,
        external_session_id: str | None,
    ) -> None:
        raise NotImplementedError