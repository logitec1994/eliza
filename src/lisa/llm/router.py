from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
import time
from typing import Any

from lisa.core.config import LLMRolesConfig
from lisa.llm.base import LLMChatResponse, LLMError, LLMProvider
from lisa.llm.prompts.roles import get_role_prompt


@dataclass
class RoleMetrics:
    calls: int = 0
    errors: int = 0
    total_duration_ms: int = 0
    total_tokens: int = 0
    last_duration_ms: int | None = None

    @property
    def avg_duration_ms(self) -> float:
        if self.calls == 0:
            return 0.0
        return self.total_duration_ms / self.calls


@dataclass
class RouterMetrics:
    by_role: dict[str, RoleMetrics] = field(
        default_factory=lambda: {
            "surface": RoleMetrics(),
            "deep": RoleMetrics(),
            "reflection": RoleMetrics(),
        }
    )

    def record(self, role: str, duration_ms: int, tokens: int | None, *, ok: bool) -> None:
        bucket = self.by_role.setdefault(role, RoleMetrics())
        bucket.calls += 1
        bucket.total_duration_ms += max(0, duration_ms)
        bucket.last_duration_ms = max(0, duration_ms)
        if tokens is not None:
            bucket.total_tokens += max(0, tokens)
        if not ok:
            bucket.errors += 1


class LLMRouter:
    """Routes requests across logical roles (surface, deep, reflection) with config toggles."""

    def __init__(
        self,
        provider: LLMProvider,
        roles_config: LLMRolesConfig | None = None,
    ) -> None:
        self._provider = provider
        self._roles_cfg = roles_config or LLMRolesConfig()
        self.metrics = RouterMetrics()

    def is_role_enabled(self, role: str) -> bool:
        if role == "surface":
            return self._roles_cfg.surface_enabled
        if role == "reflection":
            return self._roles_cfg.reflection_enabled
        return True

    def _inject_role_prompt(
        self, role: str, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        prompt = get_role_prompt(role, self._roles_cfg.prompts)
        if messages and messages[0].get("role") == "system":
            merged = [{"role": "system", "content": f"{prompt}\n\n{messages[0]['content']}"}]
            merged.extend(messages[1:])
            return merged
        return [{"role": "system", "content": prompt}, *messages]

    async def complete_role(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMChatResponse | None:
        if not self.is_role_enabled(role):
            return None

        routed_messages = self._inject_role_prompt(role, messages)
        started = time.monotonic()
        try:
            resp = await self._provider.chat(
                routed_messages,
                role=role,
                tools=tools,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except LLMError:
            duration_ms = int((time.monotonic() - started) * 1000)
            self.metrics.record(role, duration_ms, None, ok=False)
            raise

        duration_ms = int((time.monotonic() - started) * 1000)
        tokens = resp.usage.total_tokens
        if tokens is None:
            est_p = resp.usage.estimated_prompt_tokens or 0
            est_c = resp.usage.estimated_completion_tokens or 0
            tokens = est_p + est_c
        self.metrics.record(role, duration_ms, tokens, ok=True)
        return resp

    async def stream_role(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        if not self.is_role_enabled(role):
            return

        routed_messages = self._inject_role_prompt(role, messages)
        started = time.monotonic()
        total_chars = 0
        try:
            async for chunk in self._provider.stream(
                routed_messages,
                role=role,
                temperature=temperature,
                max_tokens=max_tokens,
            ):
                total_chars += len(chunk)
                yield chunk
        except LLMError:
            duration_ms = int((time.monotonic() - started) * 1000)
            self.metrics.record(role, duration_ms, None, ok=False)
            raise

        duration_ms = int((time.monotonic() - started) * 1000)
        self.metrics.record(role, duration_ms, max(1, total_chars // 4), ok=True)