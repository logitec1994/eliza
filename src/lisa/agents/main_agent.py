
import json
from typing import Any

from lisa.infrastructure.llm_client import LLMClient


class MainAgentError(Exception):
    """Base exception for MainAgent errors."""


class MainAgent:
    def __init__(
        self,
        llm_client: LLMClient,
        system_prompt: str,
    ) -> None:
        self._llm_client = llm_client
        self._system_prompt = system_prompt

    async def generate_response(
        self,
        user_message: str,
        agent_results: dict[str, Any],
    ) -> str:
        if not user_message.strip():
            raise MainAgentError("User message cannot be empty.")

        if not isinstance(agent_results, dict):
            raise MainAgentError("Agent results must be a dictionary.")

        input_data = {
            "user_message": user_message,
            "agent_results": agent_results,
        }

        response = await self._llm_client.chat(
            messages=[
                {
                    "role": "system",
                    "content": self._system_prompt,
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        input_data,
                        ensure_ascii=False,
                    ),
                },
            ],
            temperature=0.7,
        )

        if not response.strip():
            raise MainAgentError("MainAgent returned an empty response.")

        return response.strip()
