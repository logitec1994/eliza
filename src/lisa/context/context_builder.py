import yaml
from typing import Dict, Any
from src.lisa.infrastructure.time_provider import TimeProvider 
from src.lisa.data.emotion_state import EmotionState
from src.lisa.data.energy_state import EnergyState
from pathlib import Path

def load_yaml_data(path: str) -> Dict[str, Any]:
    with open(path, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)

def load_identity(path: str) -> Dict[str, Any]:
    """Loads the identity data from a YAML file."""
    try:
        return load_yaml_data(path)
    except FileNotFoundError:
        print(f"Error: Identity file not found at {path}")
        return {}

def load_personality(path: str) -> Dict[str, Any]:
    """Loads the personality data from a YAML file."""
    try:
        return load_yaml_data(path)
    except FileNotFoundError:
        print(f"Error: Personality file not found at {path}")
        return {}

class ContextBuilder:
    """
    Сборщик контекста (Слой 1).
    Aggregates data about Lisa and the current situation to inform the LLM.
    """
    
    def __init__(self, time_provider: TimeProvider):
        self.time_provider = time_provider
        
    def get_context(self) -> Dict[str, Any]:
        """
        Assembles and formats the context for the LLM according to the schema.
        """
        # 1. Load Static/Template Data from YAML
        identity_path = Path("src/lisa/data/identity.yaml")
        personality_path = Path("src/lisa/data/personality.yaml")

        identity_data = load_identity(str(identity_path))
        personality_data = load_personality(str(personality_path))

        # 2. Load Current Dynamic State
        # NOTE: Assuming load_emotion_state and load_energy_state now return the defined structures
        try:
            # Placeholder for actual state loading functions
            emotion_data: EmotionState = {"emotions": {"sadness": {"intensity_scale": 0.0}}}
            energy_data: EnergyState = {"energy": {"level": 0.0}}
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
                # Accessing the specific intensity scale from the defined structure
                "emotion_intensity": emotion_data.get("emotions", {}).get("sadness", {}).get("intensity_scale", 0.0),
                "energy_level": energy_data.get("energy", {}).get("level", 0.0),
                "focus": "General" 
            },
            "temporal_context": {
                "current_datetime": current_time.isoformat(),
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
