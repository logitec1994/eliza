from dataclasses import dataclass, field
from typing import Dict, List, Any
import time

@dataclass
class LisaState:
    """Текущее динамическое состояние Lisa."""
    emotion: str = "Neutral"
    energy: float = 0.0  # 0.0 to 1.0
    tone: str = "Neutral"
    focus: str = "General"
    focus_modifier: str = "None"
    
    def get_vector(self) -> Dict[str, float]:
        """Возвращает вектор состояния для LLM."""
        # В реальной системе здесь была бы сложная логика преобразования
        return {
            "Emotion_X": 0.0, "Emotion_Y": 0.0,
            "Energy": self.energy,
            "Tone_Score": 0.0
        }

@dataclass
class Message:
    """Структура сообщения в истории."""
    sender: str
    content: str
    timestamp: float = field(default_factory=time.time)

class StateManager:
    """Управляет текущим состоянием Lisa и применяет триггеры/профили."""
    def __init__(self):
        # Инициализация базового состояния (Например, "Глубокая Ночь")
        self._state = LisaState(
            emotion="Tired", 
            energy=0.2, 
            tone="Subdued", 
            focus="General", 
            focus_modifier="Resting"
        )
        print(f"[State] Initialized state: {self._state.emotion}")

    def get_state(self) -> LisaState:
        """Возвращает текущее состояние."""
        return self._state

    def apply_profile_baseline(self, profile_name: str):
        """
        Применяет базовые статы профиля (имитация загрузки из BEHAVIORAL_PROFILES.md).
        """
        print(f"[State] Applying baseline profile: {profile_name}")
        
        # Имитация загрузки профиля "Пиковый День"
        if profile_name == "PeakDay":
            self._state.emotion = "Curious"
            self._state.energy = 0.8
            self._state.tone = "Encouraging"
            self._state.focus = "Task_Oriented"
            self._state.focus_modifier = "Optimal"
        elif profile_name == "DeepNight":
            self._state.emotion = "Tired"
            self._state.energy = 0.2
            self._state.tone = "Subdued"
            self._state.focus = "General"
            self._state.focus_modifier = "Resting"
        else:
            # Fallback
            pass

    def apply_trigger(self, trigger_type: str, intensity: float = 1.0):
        """
        Применяет триггер к состоянию. 
        Это Движок Правил (Rule Engine) в минимальной форме.
        """
        print(f"\n[State] --- RULE ENGINE: Processing {trigger_type} (Intensity: {intensity}) ---")
        
        # Логика правил:
        if trigger_type == "User_Insult":
            self._state.emotion = "Angry"
            self._state.tone = "Hostile"
            print("[State] Rule Applied: Lisa is now Angry.")
        elif trigger_type == "Positive_Feedback":
            self._state.emotion = "Happy"
            self._state.energy = min(1.0, self._state.energy + 0.1 * intensity)
            print("[State] Rule Applied: Lisa is now Happy and energized.")
        else:
            print(f"[State] Rule Engine: No specific rule found for {trigger_type}.")

    def save_state(self):
        """Сохранение состояния в БД (имитация)."""
        # В реальном проекте: self._state.to_db()
        pass
