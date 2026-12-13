
from src.lisa.context.context_builder import ContextBuilder
from src.lisa.infrastructure.time_provider import TimeProvider

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

from lisa.agents.emotion_agent import EmotionAgent, EmotionAgentError
from lisa.agents.main_agent import MainAgent, MainAgentError
from lisa.infrastructure.llm_client import LLMClient, LLMClientError
from lisa.agents.energy_agent import EnergyAgent, EnergyAgentError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "src" / "lisa" / "data"
PROMPTS_DIR = PROJECT_ROOT / "src" / "lisa" / "prompts"


class Settings(BaseSettings):
    llm_api_key: str
    llm_base_url: str
    llm_model: str

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


def load_yaml(filename: str) -> dict[str, Any]:
    path = DATA_DIR / filename

    with path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)

    if not isinstance(data, dict):
        raise ValueError(f"Invalid YAML structure in {filename}")

    return data


def load_prompt(filename: str) -> str:
    path = PROMPTS_DIR / filename
    prompt = path.read_text(encoding="utf-8").strip()

    if not prompt:
        raise ValueError(f"Prompt file is empty: {filename}")

    return prompt


async def run_console() -> None:
    settings = Settings()

    emotion_prompt = load_prompt("emotion_agent.txt")
    main_prompt = load_prompt("main_agent.txt")
    energy_prompt = load_prompt("energy_agent.txt")

        time_provider = TimeProvider()
        context_builder = ContextBuilder(time_provider)
        
        async with LLMClient(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
        ) as llm_client:

        emotion_agent = EmotionAgent(
            llm_client=llm_client,
            system_prompt=emotion_prompt,
        )

        main_agent = MainAgent(
            llm_client=llm_client,
            system_prompt=main_prompt,
            context_builder=context_builder
        )

        energy_agent = EnergyAgent(
            llm_client=llm_client,
            system_prompt=energy_prompt,
        )

        print("Lisa запущена. Для выхода введи /exit.")

        while True:
            try:
                user_message = input("\nТы: ").strip()

            except EOFError:
                break

            if user_message.lower() == "/exit":
                break

            if not user_message:
                continue

            try:
                emotion_model = load_yaml("emotion_model.yaml")
                emotion_state = load_yaml("emotion_state.yaml")

                emotion_result = await emotion_agent.analyze(
                    user_message=user_message,
                    emotion_model=emotion_model,
                    emotion_state=emotion_state,
                )

                energy_model = load_yaml("energy_model.yaml")
                energy_state = load_yaml("energy_state.yaml")

                energy_result = await energy_agent.analyze(
                    user_message=user_message,
                    energy_model=energy_model,
                    energy_state=energy_state,
                )

                import json

                print(
                    "\n[DEBUG] EmotionAgent result:\n"
                    + json.dumps(
                        emotion_result,
                        ensure_ascii=False,
                        indent=2,
                    )
                )

                agent_results = {
                    "emotion": emotion_result,
                    "energy": energy_result,
                }

                response = await main_agent.generate_response(
                    user_message=user_message,
                    agent_results=agent_results,
                )

                print(f"\nLisa: {response}")

            except (
                LLMClientError,
                EmotionAgentError,
                EnergyAgentError,
                MainAgentError,
                OSError,
                yaml.YAMLError,
                ValueError,
            ) as exc:
                print(f"\nОшибка обработки сообщения: {exc}")

        print("\nLisa завершает работу.")


def main() -> None:
    try:
        asyncio.run(run_console())
    except KeyboardInterrupt:
        print("\nLisa завершает работу.")


if __name__ == "__main__":
    main()
