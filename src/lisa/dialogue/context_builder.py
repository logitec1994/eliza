from __future__ import annotations

from typing import Any

from lisa.database.repositories.conversations import MessageRecord


def _approx_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text) // 4)


class ContextBuilder:
    def __init__(
        self,
        *,
        max_context_tokens: int = 32768,
        reserve_for_response: int = 4096,
        max_history_messages: int = 30,
        system_prompt: str = "Ты — Lisa, локальный AI-ассистент. Отвечай по делу и понятно.",
    ) -> None:
        self.max_context_tokens = max_context_tokens
        self.reserve_for_response = reserve_for_response
        self.max_history_messages = max_history_messages
        self.system_prompt = system_prompt

    @property
    def prompt_budget(self) -> int:
        return max(256, self.max_context_tokens - self.reserve_for_response)

    def build(
        self,
        *,
        history: list[MessageRecord],
        user_message: str,
        active_tasks_summary: str | None = None,
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.system_prompt}]
        used_tokens = _approx_tokens(self.system_prompt)

        if active_tasks_summary:
            task_note = f"[Активные задачи]: {active_tasks_summary}"
            t_cost = _approx_tokens(task_note)
            if used_tokens + t_cost < self.prompt_budget:
                messages.append({"role": "system", "content": task_note})
                used_tokens += t_cost

        user_msg_dict = {"role": "user", "content": user_message}
        user_cost = _approx_tokens(user_message)

        recent = history[-self.max_history_messages :] if self.max_history_messages > 0 else []
        selected_rev: list[dict[str, Any]] = []
        for rec in reversed(recent):
            if rec.role not in ("user", "assistant", "system", "tool"):
                continue
            cost = _approx_tokens(rec.content)
            if used_tokens + cost + user_cost > self.prompt_budget:
                break
            selected_rev.append({"role": rec.role, "content": rec.content})
            used_tokens += cost

        messages.extend(reversed(selected_rev))
        if not messages or messages[-1] != user_msg_dict:
            messages.append(user_msg_dict)
        return messages