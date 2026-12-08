from typing import Any

from lisa.core.config import LLMRolesConfig
from lisa.llm.base import LLMChatResponse, LLMProvider, TokenUsage
from lisa.llm.router import LLMRouter


class FakeProvider(LLMProvider):
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[dict[str, Any]]]] = []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        role: str = "deep",
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMChatResponse:
        self.calls.append((role, messages))
        return LLMChatResponse(
            content=f"reply:{role}",
            model="test-model",
            usage=TokenUsage(
                prompt_tokens=10, completion_tokens=5, total_tokens=15, is_estimated=False
            ),
        )

    async def stream(self, messages: list[dict[str, Any]], **kwargs: Any):
        yield "chunk"

    async def health_check(self) -> bool:
        return True


async def test_router_role_prompts_disabling_and_metrics() -> None:
    provider = FakeProvider()
    router = LLMRouter(
        provider,
        LLMRolesConfig(
            surface_enabled=False,
            reflection_enabled=True,
            prompts={"reflection": "CUSTOM_REFLECTION_PROMPT"},
        ),
    )

    assert router.is_role_enabled("surface") is False
    assert await router.complete_role("surface", [{"role": "user", "content": "hi"}]) is None
    assert len(provider.calls) == 0

    deep_res = await router.complete_role("deep", [{"role": "user", "content": "task"}])
    refl_res = await router.complete_role("reflection", [{"role": "user", "content": "log"}])

    assert deep_res is not None and deep_res.content == "reply:deep"
    assert refl_res is not None and refl_res.content == "reply:reflection"
    assert provider.calls[1][1][0]["content"].startswith("CUSTOM_REFLECTION_PROMPT")

    assert router.metrics.by_role["surface"].calls == 0
    assert router.metrics.by_role["deep"].calls == 1
    assert router.metrics.by_role["deep"].total_tokens == 15
    assert router.metrics.by_role["reflection"].calls == 1