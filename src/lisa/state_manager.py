import json
import re
import sqlite3
from datetime import datetime
from typing import Dict, Any, Optional
from src.lisa.data.emotion_state import EmotionState
from src.lisa.data.energy_state import EnergyState
from src.lisa.database.repositories.tasks_outbox import TaskOutboxRepository

class StateManager:
    """
    Manages Lisa's current state, loads profiles, and applies effects.
    This is the core of Layer 1, responsible for mutable state and persistence.
    """
    def __init__(
        self, 
        profiles_path: str, 
        rules_path: str,
        repo: TaskOutboxRepository
    ):
        # Initialize repository
        self.repo = repo
        
        # Load static data
        self.behavioral_profiles = self._load_profiles(profiles_path)
        self.rules = self._load_rules(rules_path)
        
        # Load current state from persistence
        self.current_state = self._load_state()
        print(f"State Manager initialized. Current state: {self.current_state.get('emotion')}")

    def _load_profiles(self, path: str) -> Dict[str, Any]:
        """
        Reads and parses BEHAVIORAL_PROFILES.md into a usable dictionary.
        """
        profiles = {}
        try:
            with open(path, 'r', encoding='utf-8') as f:
                content = f.read()
        except FileNotFoundError:
            print(f"Error: Profiles file not found at {path}")
            return {}

        # Regex to find sections (e.g., "1. Глубокая Ночь") and key-value pairs
        sections = re.split(r'\n\n## \d+\s+.*?\n', content)
        
        for section in sections:
            if not section.strip():
                continue
            
            # Extract the segment name (e.g., "Глубокая Ночь")
            match = re.search(r'#\s+.*?(\w+)', section)
            segment_name = match.group(1) if match else "Unknown"
            
            profile = {}
            # Extract key-value pairs (e.g., "Emotion: Tired (-2.0, -4.0)")
            for line in section.split('\n'):
                line = line.strip()
                if ':' in line and not line.startswith('*'):
                    key, value_str = [part.strip() for part in line.split(':', 1)]
                    
                    # Simple parsing for numerical values (e.g., "0.2", "+4.5")
                    if re.match(r'^[+-]?(\d*\.?\d+)', value_str):
                        try:
                            profile[key] = float(value_str)
                        except ValueError:
                            profile[key] = value_str
                    else:
                        profile[key] = value_str
            
            profiles[segment_name] = profile
            
        return profiles

    def _load_rules(self, path: str) -> Dict[str, Any]:
        # Загрузка правил из rules.json
        try:
            with open(path, 'r') as f:
                return json.load(f)
        except FileNotFoundError:
            print(f"Error: Rules file not found at {path}")
            return {}

    def _determine_initial_state(self) -> Dict[str, Any]:
        # Logic to determine the current segment (based on time)
        now = datetime.now()
        hour = now.hour
        
        if 0 <= hour < 6:
            segment = "Глубокая Ночь"
        elif 6 <= hour < 10:
            segment = "Раннее Утро"
        elif 10 <= hour < 18:
            segment = "Пиковый День"
        elif 18 <= hour < 23:
            segment = "Вечер"
        else:
            segment = "Neutral" # Fallback
            
        return self.behavioral_profiles.get(segment, self.behavioral_profiles["Neutral"])

    def _load_state(self) -> Dict[str, Any]:
        """
        Loads the current state from the database.
        """
        # In a real scenario, we would query the database for the latest state record.
        # For now, we return a default state if no record is found.
        print("Attempting to load state from repository...")
        # Placeholder: Assume the repository has a method to fetch the last state
        # return self.repo.get_last_state() 
        return self._determine_initial_state()

    def save_state(self, conn: sqlite3.Connection):
        """
        Saves the current state to the database.
        """
        # In a real scenario, this would create or update a state record.
        # We use the TaskOutboxRepository's enqueue_event as a placeholder for state updates.
        self.repo.enqueue_event(
            conn=conn,
            event_id=f"state_update_{datetime.now().timestamp()}",
            event_type="STATE_CHANGE",
            payload=self.current_state
        )
        print("Current state saved to repository.")


    def apply_effect(self, effect_name: str, delta: Dict[str, Any]):
        """
        Applies an effect to the current state and persists the change.
        """
        if effect_name not in self.rules.get('effects', {}):
            print(f"Error: Effect {effect_name} not found.")
            return

        effect_data = self.rules['effects'][effect_name]
        
        for param, value in delta.items():
            if param in self.current_state:
                if isinstance(value, (float, int)):
                    # Apply numerical delta
                    self.current_state[param] += value
                else:
                    # For discrete parameters (Tone, Focus, etc.)
                    self.current_state[param] = value
        
        print(f"Effect '{effect_name}' applied. New state: {self.current_state}")
        
        # Persist the new state immediately after modification
        # NOTE: In a real application, the connection (conn) would be passed here.
        # For this example, we assume a connection is available or handled by the caller.
        # self.save_state(conn) 

    def process_user_message(self, user_message: str):
        """
        Checks the user message against defined rules and applies effects.
        """
        rules = self.rules.get('rules', [])
        
        for rule in rules:
            trigger_type = rule.get("trigger_type")
            action = rule.get("action")
            
            if trigger_type == "MessageContent":
                keywords = rule.get("keywords", [])
                
                # Check if any keyword is present in the user message
                if any(keyword.lower() in user_message.lower() for keyword in keywords):
                    print(f"Trigger matched: {action} via keywords.")
                    self.apply_effect(action, rule.get("effect", {}).get("delta", {}))
                    # Assuming one trigger per message for simplicity
                    break
            
            # Future logic for other trigger types (SystemTime, etc.) would go here
            
    def get_current_state(self) -> Dict[str, Any]:
        return self.current_state
