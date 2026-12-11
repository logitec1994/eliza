
import json
import math
from typing import Any

from lisa.infrastructure.llm_client import LLMClient


class EnergyAgentError(Exception):
    """Base exception for EnergyAgent errors."""


class EnergyAgent:
    def __init__(
        self,
        llm_client: LLMClient,
        system_prompt: str,
    ) -> None:
        self._llm_client = llm_client
        self._system_prompt = system_prompt

    async def analyze(
        self,
        user_message: str,
        energy_model: dict[str, Any],
        energy_state: dict[str, Any],
    ) -> dict[str, Any]:
        energy = energy_state.get("energy")
        model = energy_model.get("energy")

        if not isinstance(energy, dict) or not isinstance(model, dict):
            raise EnergyAgentError(
                "Invalid energy model or energy state structure."
            )

        level = energy.get("level")

        if (
            isinstance(level, bool)
            or not isinstance(level, (int, float))
            or not math.isfinite(level)
            or not 0.0 <= level <= 1.0
        ):
            raise EnergyAgentError(
                "Energy level must be a number between 0.0 and 1.0."
            )

        input_data = {
            "user_message": user_message,
            "energy_model": energy_model,
            "energy_level": level,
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
            temperature=0.2,
            response_format={"type": "json_object"},
        )

        try:
            result = json.loads(response)
        except json.JSONDecodeError as exc:
            raise EnergyAgentError(
                "EnergyAgent returned invalid JSON."
            ) from exc

        self._validate_result(result)

        return {
            "level": level,
            "behavioral_guidance": result["behavioral_guidance"],
            "summary": result["summary"],
        }

    @staticmethod
    def _validate_result(result: Any) -> None:
        if not isinstance(result, dict):
            raise EnergyAgentError(
                "EnergyAgent result must be a JSON object."
            )

        guidance = result.get("behavioral_guidance")
        summary = result.get("summary")

        if not isinstance(guidance, list) or not all(
            isinstance(item, str) and item.strip()
            for item in guidance
        ):
            raise EnergyAgentError(
                "behavioral_guidance must be a list of non-empty strings."
            )

        if not isinstance(summary, str) or not summary.strip():
            raise EnergyAgentError(
                "summary must be a non-empty string."
            )
