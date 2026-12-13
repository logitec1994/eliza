import json
from datetime import datetime
from typing import Dict, Any

class StateManager:
    """
    Управляет текущим состоянием Lisa, загружает профили и применяет эффекты.
    Это ядро Слой 1, отвечающее за mutable state.
    """
    def __init__(self, profiles_path: str, rules_path: str):
        # Загрузка статических данных
        self.behavioral_profiles = self._load_profiles(profiles_path)
        self.rules = self._load_rules(rules_path)
        
        # Текущее состояние (динамический профиль)
        self.current_state = self._determine_initial_state()
        print(f"State Manager initialized. Current state: {self.current_state.get('emotion')}")

    def _load_profiles(self, path: str) -> Dict[str, Any]:
        # TODO: Реализовать чтение и парсинг BEHAVIORAL_PROFILES.md (конвертация в словарь)
        # Пока возвращаем заглушку
        return {
            "Night": {"Emotion": "Tired", "Energy": 0.2, "Tone": "Subdued", "Focus": "General", "Focus_Modifier": "Resting"},
            "Morning": {"Emotion": "Happy", "Energy": 0.5, "Tone": "Encouraging", "Focus": "Social", "Focus_Modifier": "WakingUp"},
            # ... другие сегменты
        }

    def _load_rules(self, path: str) -> Dict[str, Any]:
        # Загрузка правил из rules.json
        try:
            with open(path, 'r') as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def _determine_initial_state(self) -> Dict[str, Any]:
        # Логика определения текущего сегмента (по времени)
        now = datetime.now()
        hour = now.hour
        if 0 <= hour < 6:
            segment = "Night"
        elif 6 <= hour < 10:
            segment = "Morning"
        # ... и т.д.
        return self.behavioral_profiles.get(segment, self.behavioral_profiles["Neutral"])

    def apply_effect(self, effect_name: str, delta: Dict[str, Any]):
        """
        Применяет эффект к текущему состоянию.
        :param effect_name: Имя эффекта из rules.json.
        :param delta: Изменение параметров.
        """
        if effect_name not in self.rules['effects']:
            print(f"Error: Effect {effect_name} not found.")
            return

        effect_data = self.rules['effects'][effect_name]
        
        for param, value in delta.items():
            if param in self.current_state:
                if isinstance(value, (float, int)):
                    self.current_state[param] += value
                else:
                    # Для дискретных параметров (Tone, Focus, etc.)
                    self.current_state[param] = value
        
        print(f"Effect '{effect_name}' applied. New state: {self.current_state}")

    def get_current_state(self) -> Dict[str, Any]:
        return self.current_state