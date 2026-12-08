from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
import time
from typing import Any

import httpx

from lisa.core.config import LLMSection
from lisa.database.connection import Database
from lisa.database.repositories.llm_usage import LLMUsageRecord, LLMUsageRepository
from lisa.llm.base import LLMChatResponse, LLMError, LLMProvider, TokenUsage


def _estimate_tokens_from_text(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


def _extract_usage(
    payload: dict[str, Any],
    prompt_text: str,
    completion_text: str,
) -> TokenUsage:
    raw_usage = payload.get("usage")
    if isinstance(raw_usage, dict):
        prompt_t = raw_usage.get("prompt_tokens")
        completion_t = raw_usage.get("completion_tokens")
        total_t = raw_usage.get("total_tokens")
        p_int = int(prompt_t) if isinstance(prompt_t, int) else None
        c_int = int(completion_t) if isinstance(completion_t, int) else None
        t_int = (
            int(total_t)
            if isinstance(total_t, int)
            else (p_int + c_int if p_int is not None and c_int is not None else None)
        )
        return TokenUsage(
            prompt_tokens=p_int,
            completion_tokens=c_int,
            total_tokens=t_int,
            estimated_prompt_tokens=_estimate_tokens_from_text(prompt_text) if p_int is None else None,
            estimated_completion_tokens=(
                _estimate_tokens_from_text(completion_text) if c_int is None else None
            ),
            is_estimated=(p_int is None or c_int is None),
        )

    return TokenUsage(
        prompt_tokens=None,
        completion_tokens=None,
        total_tokens=None,
        estimated_prompt_tokens=_estimate_tokens_from_text(prompt_text),
        estimated_completion_tokens=_estimate_tokens_from_text(completion_text),
        is_estimated=True,
    )


class OpenAICompatibleProvider(LLMProvider):
    def __init__(
        self,
        config: LLMSection,
        *,
        api_key: str = "local",
        db: Database | None = None,
        usage_repo: LLMUsageRepository | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.config = config
        self.api_key = api_key
        self._db = db
        self._usage_repo = usage_repo or LLMUsageRepository()
        self._base_url = str(config.base_url).rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(float(config.request_timeout_seconds)),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _record_usage(
        self,
        *,
        role: str,
        duration_ms: int,
        status: str,
        usage: TokenUsage | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        if self._db is None:
            return
        rec = LLMUsageRecord(
            provider=self.config.provider,
            model=self.config.model,
            role=role,
            prompt_tokens=usage.prompt_tokens if usage else None,
            completion_tokens=usage.completion_tokens if usage else None,
            total_tokens=usage.total_tokens if usage else None,
            estimated_prompt_tokens=usage.estimated_prompt_tokens if usage else None,
            estimated_completion_tokens=usage.estimated_completion_tokens if usage else None,
            is_estimated=usage.is_estimated if usage else True,
            duration_ms=duration_ms,
            status="ok" if status == "ok" else "error",
            error_code=error_code,
            error_message=error_message,
        )
        with self._db.transaction() as conn:
            self._usage_repo.record_request(conn, rec)

    def _build_payload(
        self,
        messages: list[dict[str, Any]],
        *,
        stream: bool,
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "stream": stream,
            "temperature": temperature if temperature is not None else self.config.temperature,
            "max_tokens": max_tokens if max_tokens is not None else self.config.reserve_for_response,
        }
        if tools:
            if not self.config.capabilities.tool_calling:
                raise LLMError(
                    "TOOL_CALLING_DISABLED",
                    "Tool calling is disabled in model capabilities",
                    retryable=False,
                )
            payload["tools"] = tools
            if not self.config.capabilities.parallel_tool_calls:
                payload["parallel_tool_calls"] = False
        return payload

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        role: str = "deep",
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMChatResponse:
        payload = self._build_payload(
            messages,
            stream=False,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        prompt_text = "\n".join(str(m.get("content", "")) for m in messages)
        attempts_allowed = self.config.max_retries
        attempt = 0
        started = time.monotonic()

        while True:
            try:
                resp = await self._client.post("/chat/completions", json=payload)
                duration_ms = int((time.monotonic() - started) * 1000)

                if resp.status_code in (429, 500, 502, 503, 504):
                    err = LLMError(
                        f"HTTP_{resp.status_code}",
                        f"Upstream LLM returned HTTP {resp.status_code}",
                        retryable=True,
                    )
                    if attempt < attempts_allowed:
                        attempt += 1
                        await asyncio.sleep(min(0.2 * attempt, 1.0))
                        continue
                    self._record_usage(
                        role=role,
                        duration_ms=duration_ms,
                        status="error",
                        error_code=err.code,
                        error_message=err.message,
                    )
                    raise err

                if resp.status_code >= 400:
                    err = LLMError(
                        f"HTTP_{resp.status_code}",
                        f"Upstream LLM rejected request (HTTP {resp.status_code})",
                        retryable=False,
                    )
                    self._record_usage(
                        role=role,
                        duration_ms=duration_ms,
                        status="error",
                        error_code=err.code,
                        error_message=err.message,
                    )
                    raise err

                try:
                    data = resp.json()
                except json.JSONDecodeError as exc:
                    err = LLMError("INVALID_JSON", "Invalid JSON in LLM response", retryable=False)
                    self._record_usage(
                        role=role,
                        duration_ms=duration_ms,
                        status="error",
                        error_code=err.code,
                        error_message=err.message,
                    )
                    raise err from exc

                choices = data.get("choices")
                if not isinstance(choices, list) or not choices:
                    err = LLMError("EMPTY_RESPONSE", "LLM returned empty choices", retryable=False)
                    self._record_usage(
                        role=role,
                        duration_ms=duration_ms,
                        status="error",
                        error_code=err.code,
                        error_message=err.message,
                    )
                    raise err

                choice0 = choices[0]
                msg = choice0.get("message") if isinstance(choice0, dict) else {}
                content = msg.get("content") if isinstance(msg, dict) else ""
                tool_calls = msg.get("tool_calls") if isinstance(msg, dict) else None
                finish_reason = (
                    choice0.get("finish_reason") if isinstance(choice0, dict) else None
                )

                content_str = content if isinstance(content, str) else ""
                if not content_str and not tool_calls:
                    err = LLMError(
                        "EMPTY_CONTENT", "LLM returned empty message content", retryable=False
                    )
                    self._record_usage(
                        role=role,
                        duration_ms=duration_ms,
                        status="error",
                        error_code=err.code,
                        error_message=err.message,
                    )
                    raise err

                usage = _extract_usage(data, prompt_text, content_str)
                self._record_usage(role=role, duration_ms=duration_ms, status="ok", usage=usage)
                return LLMChatResponse(
                    content=content_str,
                    model=str(data.get("model") or self.config.model),
                    usage=usage,
                    tool_calls=tool_calls if isinstance(tool_calls, list) else None,
                    finish_reason=str(finish_reason) if finish_reason is not None else None,
                )

            except httpx.TimeoutException as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                if attempt < attempts_allowed:
                    attempt += 1
                    await asyncio.sleep(min(0.2 * attempt, 1.0))
                    continue
                err = LLMError("LLM_TIMEOUT", "LLM request timed out", retryable=True)
                self._record_usage(
                    role=role,
                    duration_ms=duration_ms,
                    status="error",
                    error_code=err.code,
                    error_message=err.message,
                )
                raise err from exc

            except httpx.ConnectError as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                if attempt < attempts_allowed:
                    attempt += 1
                    await asyncio.sleep(min(0.2 * attempt, 1.0))
                    continue
                err = LLMError(
                    "LLM_UNAVAILABLE", "Cannot connect to LLM endpoint", retryable=True
                )
                self._record_usage(
                    role=role,
                    duration_ms=duration_ms,
                    status="error",
                    error_code=err.code,
                    error_message=err.message,
                )
                raise err from exc

            except httpx.HTTPError as exc:
                duration_ms = int((time.monotonic() - started) * 1000)
                err = LLMError("HTTP_ERROR", f"HTTP transport error: {exc}", retryable=False)
                self._record_usage(
                    role=role,
                    duration_ms=duration_ms,
                    status="error",
                    error_code=err.code,
                    error_message=err.message,
                )
                raise err from exc

    async def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        role: str = "deep",
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        if not self.config.capabilities.streaming or not self.config.streaming:
            resp = await self.chat(
                messages, role=role, temperature=temperature, max_tokens=max_tokens
            )
            yield resp.content
            return

        payload = self._build_payload(
            messages,
            stream=True,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        prompt_text = "\n".join(str(m.get("content", "")) for m in messages)
        started = time.monotonic()
        chunks_out: list[str] = []

        try:
            async with self._client.stream("POST", "/chat/completions", json=payload) as resp:
                if resp.status_code >= 400:
                    duration_ms = int((time.monotonic() - started) * 1000)
                    err = LLMError(
                        f"HTTP_{resp.status_code}",
                        f"Streaming LLM request failed (HTTP {resp.status_code})",
                        retryable=resp.status_code in (429, 500, 502, 503, 504),
                    )
                    self._record_usage(
                        role=role,
                        duration_ms=duration_ms,
                        status="error",
                        error_code=err.code,
                        error_message=err.message,
                    )
                    raise err

                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    data_str = line[6:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk_json = json.loads(data_str)
                    except json.JSONDecodeError as exc:
                        duration_ms = int((time.monotonic() - started) * 1000)
                        err = LLMError(
                            "STREAM_INVALID_JSON",
                            "Malformed SSE chunk in LLM stream",
                            retryable=False,
                        )
                        self._record_usage(
                            role=role,
                            duration_ms=duration_ms,
                            status="error",
                            error_code=err.code,
                            error_message=err.message,
                        )
                        raise err from exc

                    choices = chunk_json.get("choices") or []
                    if choices and isinstance(choices[0], dict):
                        delta = choices[0].get("delta") or {}
                        token = delta.get("content")
                        if isinstance(token, str) and token:
                            chunks_out.append(token)
                            yield token

        except httpx.TimeoutException as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            err = LLMError("LLM_STREAM_TIMEOUT", "LLM stream timed out", retryable=True)
            self._record_usage(
                role=role,
                duration_ms=duration_ms,
                status="error",
                error_code=err.code,
                error_message=err.message,
            )
            raise err from exc

        except httpx.ConnectError as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            err = LLMError("LLM_UNAVAILABLE", "Cannot connect to LLM endpoint", retryable=True)
            self._record_usage(
                role=role,
                duration_ms=duration_ms,
                status="error",
                error_code=err.code,
                error_message=err.message,
            )
            raise err from exc

        except LLMError:
            raise

        except httpx.HTTPError as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            err = LLMError("HTTP_ERROR", f"Stream HTTP error: {exc}", retryable=False)
            self._record_usage(
                role=role,
                duration_ms=duration_ms,
                status="error",
                error_code=err.code,
                error_message=err.message,
            )
            raise err from exc

        duration_ms = int((time.monotonic() - started) * 1000)
        usage = _extract_usage({}, prompt_text, "".join(chunks_out))
        self._record_usage(role=role, duration_ms=duration_ms, status="ok", usage=usage)

    async def health_check(self) -> bool:
        try:
            resp = await self._client.get("/models")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False