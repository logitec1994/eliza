from __future__ import annotations

from dataclasses import dataclass
import sqlite3
from typing import Literal


@dataclass(frozen=True)
class LLMUsageRecord:
    provider: str
    model: str
    role: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    estimated_prompt_tokens: int | None
    estimated_completion_tokens: int | None
    is_estimated: bool
    duration_ms: int
    status: Literal["ok", "error"]
    error_code: str | None = None
    error_message: str | None = None


class LLMUsageRepository:
    def record_request(self, conn: sqlite3.Connection, entry: LLMUsageRecord) -> int:
        cur = conn.execute(
            """
            INSERT INTO llm_requests (
                provider, model, role,
                prompt_tokens, completion_tokens, total_tokens,
                estimated_prompt_tokens, estimated_completion_tokens, is_estimated,
                duration_ms, status, error_code, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                entry.provider,
                entry.model,
                entry.role,
                entry.prompt_tokens,
                entry.completion_tokens,
                entry.total_tokens,
                entry.estimated_prompt_tokens,
                entry.estimated_completion_tokens,
                1 if entry.is_estimated else 0,
                entry.duration_ms,
                entry.status,
                entry.error_code,
                entry.error_message,
            ),
        )
        return int(cur.lastrowid)