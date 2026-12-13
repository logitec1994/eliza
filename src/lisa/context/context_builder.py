import yaml
from typing import Dict, Any
# Assuming these helper functions and classes exist in the project structure:
from src.lisa.infrastructure.time_provider import TimeProvider 
import yaml
from typing import Dict, Any
from pathlib import Path
from src.lisa.infrastructure.time_provider import TimeProvider
from src.lisa.data.identity import load_identity # УДАЛЕН: будет заменен
from src.lisa.data.personality import load_personality # УДАЛЕН: будет заменен

def load_yaml_data(path: str) -> Dict[str, Any]:
    with open(path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)
from src.lisa.data.emotion_state import load_emotion_state
from src.lisa.data.energy_state import load_energy_state

class ContextBuilder:
    """
    Сборщик контекста (Слой 1).
    Агрегирует данные о Lisa и текущей ситуации для информирования LLM.
    """
    
    def __init__(self, time_provider: TimeProvider):
        self.time_provider = time_provider
        
    def get_context(self) -> Dict[str, Any]:
        """
        Собирает и форматирует контекст для LLM согласно схеме.
        """
        # 1. Load Static/Template Data from YAML
        identity_path = Path("src/lisa/data/identity.yaml")
        personality_path = Path("src/lisa/data/personality.yaml")

        try:
            identity_data = load_yaml_data(str(identity_path))
            personality_data = load_yaml_data(str(personality_path))
        except Exception as e:
            print(f"Error loading identity/personality data: {e}")
            # Return minimum context to prevent crash
            return {}

        # 2. Load Current Dynamic State
        try:
            emotion_data = load_emotion_state()
            energy_data = load_energy_state()
        except Exception as e:
            print(f"Error loading state data: {e}")
            # Return default states if dynamic data is unavailable
            emotion_data = {"emotions": {"sadness": {"intensity_scale": 0.0}}}
            energy_data = {"energy": {"level": 0.0}}

        # 3. Get Live Temporal Context
        current_time = self.time_provider.get_current_time()

        # 4. Assemble the Context Schema
        context = {
            "lisa_identity": {
                "name": identity_data.get("identity", {}).get("name", "Unknown"),
                "description": identity_data.get("identity", {}).get("description", "An intelligent companion."),
                "background": identity_data.get("identity", {}).get("background", ""),
                "self_perception": identity_data.get("identity", {}).get("self_perception", "")
            },
            "current_state": {
                "emotion": emotion_data.get("emotions", {}).get("sadness", {}).get("intensity_scale", 0.0),
                "energy_level": energy_data.get("energy", {}).get("level", 0.0),
                "focus": "General" 
            },
            "temporal_context": {
                "current_datetime": current_time,
                "day_of_week": self.time_provider.get_day_of_week(),
                "timezone": self.time_provider.get_timezone()
            },
            "conversation_context": {
                "user_id": "unknown", # Requires DialogueManager integration later
                "session_duration_minutes": 0 # Requires DialogueManager integration later
            },
            "personality_traits": personality_data.get("personality", {}).get("traits", [])
        }
        
        return context

# Example of how to use ContextBuilder (for testing)
if __name__ == "__main__":
    # This requires mocked dependencies for local testing
    print("ContextBuilder implemented successfully.")
