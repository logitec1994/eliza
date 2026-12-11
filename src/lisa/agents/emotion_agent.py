
import json
from typing import Any

from lisa.infrastructure.llm_client import LLMClient


class EmotionAgentError(Exception):
    """Base exception for EmotionAgent errors."""


class EmotionAgent:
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
        emotion_model: dict[str, Any],
        emotion_state: dict[str, Any],
    ) -> dict[str, Any]:
        state = emotion_state.get("emotions")
        definitions = emotion_model.get("emotions")

        if not isinstance(state, dict) or not isinstance(definitions, dict):
            raise EmotionAgentError(
                "Invalid emotion model or emotion state structure."
            )

        if set(state) != set(definitions):
            raise EmotionAgentError(
                "Emotion model and emotion state contain different emotions."
            )

        input_data = {
            "user_message": user_message,
            "emotion_model": emotion_model,
            "initial_emotion_state": emotion_state,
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
            raise EmotionAgentError(
                "EmotionAgent returned invalid JSON."
            ) from exc

        self._validate_result(result, set(state))

        return result

    @staticmethod
    def _validate_result(
        result: Any,
        expected_emotions: set[str],
    ) -> None:
        if not isinstance(result, dict):
            raise EmotionAgentError(
                "EmotionAgent result must be a JSON object."
            )

        emotions = result.get("emotions")
        guidance = result.get("behavioral_guidance")
        summary = result.get("summary")

        if not isinstance(emotions, dict):
            raise EmotionAgentError(
                "Result must contain an emotions object."
            )

        if set(emotions) != expected_emotions:
            raise EmotionAgentError(
                "Result contains missing or unexpected emotions."
            )

        for name, intensity in emotions.items():
            if (
                isinstance(intensity, bool)
                or not isinstance(intensity, (int, float))
                or not 0.0 <= intensity <= 1.0
            ):
                raise EmotionAgentError(
                    f"Invalid intensity for emotion '{name}'."
                )

        if not isinstance(guidance, list) or not all(
            isinstance(item, str) for item in guidance
        ):
            raise EmotionAgentError(
                "behavioral_guidance must be a list of strings."
            )

        if not isinstance(summary, str) or not summary.strip():
            raise EmotionAgentError(
                "summary must be a non-empty string."
            )
