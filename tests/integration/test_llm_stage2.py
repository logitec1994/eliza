import json
from pathlib import Path

import httpx
import pytest

from lisa.core.config import LLMSection
from lisa.database.connection import Database
from lisa.database.migrations import apply_migrations
from lisa.llm.base import LLMError
from lisa.llm.openai_compatible import OpenAICompatibleProvider


def _make_llm_cfg() -> LLMSection:
    return LLMSection.model_validate(
        {
            "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:8081/v1",
            "model": "local-test-model",
            "request_timeout_seconds": 5,
            "max_retries": 1,
            "streaming": True,
            "reserve_for_response": 512,
        }
    )


async def test_chat_usage_and_missing_tokens_estimation(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    call_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        assert request.url.path == "/v1/chat/completions"
        if call_idx == 1:
            return httpx.Response(
                200,
                json={
                    "model": "local-test-model",
                    "choices": [{"message": {"content": "Hello back"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
                },
            )
        # Second response omits token counts -> actual NULL, estimated flagged
        return httpx.Response(
            200,
            json={
                "model": "local-test-model",
                "choices": [{"message": {"content": "Estimated reply"}, "finish_reason": "stop"}],
            },
        )

    provider = OpenAICompatibleProvider(
        _make_llm_cfg(), db=db, transport=httpx.MockTransport(handler)
    )
    try:
        r1 = await provider.chat([{"role": "user", "content": "Hi"}], role="deep")
        r2 = await provider.chat([{"role": "user", "content": "Second hi"}], role="deep")
    finally:
        await provider.aclose()

    assert r1.content == "Hello back"
    assert r1.usage.total_tokens == 16
    assert r1.usage.is_estimated is False

    assert r2.content == "Estimated reply"
    assert r2.usage.prompt_tokens is None
    assert r2.usage.is_estimated is True

    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM llm_requests ORDER BY id ASC;").fetchall()
    assert len(rows) == 2
    assert rows[0]["total_tokens"] == 16
    assert rows[0]["is_estimated"] == 0
    assert rows[1]["prompt_tokens"] is None
    assert rows[1]["is_estimated"] == 1


async def test_stream_and_recovery_without_restart(tmp_path: Path) -> None:
    db = Database(tmp_path / "lisa.sqlite3")
    with db.transaction() as conn:
        apply_migrations(conn)

    available = False

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200 if available else 503, json={"data": []})
        if not available:
            raise httpx.ConnectError("Connection refused", request=request)
        sse_body = "\n\n".join(
            [
                "data: " + json.dumps({"choices": [{"delta": {"content": "Part 1 "}}]}),
                "data: " + json.dumps({"choices": [{"delta": {"content": "Part 2"}}]}),
                "data: [DONE]",
            ]
        ) + "\n\n"
        return httpx.Response(200, text=sse_body, headers={"content-type": "text/event-stream"})

    provider = OpenAICompatibleProvider(
        _make_llm_cfg(), db=db, transport=httpx.MockTransport(handler)
    )
    try:
        assert await provider.health_check() is False
        with pytest.raises(LLMError) as exc_info:
            await provider.chat([{"role": "user", "content": "Ping"}])
        assert exc_info.value.code == "LLM_UNAVAILABLE"

        available = True
        assert await provider.health_check() is True

        chunks = [c async for c in provider.stream([{"role": "user", "content": "Stream me"}])]
        assert "".join(chunks) == "Part 1 Part 2"
    finally:
        await provider.aclose()