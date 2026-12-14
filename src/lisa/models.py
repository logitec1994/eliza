from dataclasses import dataclass, field
from typing import Dict, List, Any
import time
import json
import os

# --- Константы для файлов сохранения ---
STATE_FILE = "lisa_state.json"
HISTORY_FILE = "lisa_history.json"
TASKS_FILE = "lisa_tasks.json"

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

    def to_dict(self):
        return {
            "sender": self.sender,
            "content": self.content,
            "timestamp": self.timestamp
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]):
        return cls(
            sender=data["sender"],
            content=data["content"],
            timestamp=data.get("timestamp", time.time())
        )

class StateManager:
    """Управляет текущим состоянием Lisa и применяет триггеры/профили."""
    def __init__(self):
        self._state = LisaState(
            emotion="Tired", 
            energy=0.2, 
            tone="Subdued", 
            focus="General", 
            focus_modifier="Resting"
        )
        print(f"[State] Initialized state: {self._state.emotion}")
        self.load_state()

    def get_state(self) -> LisaState:
        """Возвращает текущее состояние."""
        return self._state

    def load_state(self):
        """Загружает состояние из файла."""
        if os.path.exists(STATE_FILE):
            try:
                with open(STATE_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    # Создаем новый объект LisaState из загруженных данных
                    self._state = LisaState(**data)
                    print(f"[State] State loaded successfully from {STATE_FILE}.")
            except Exception as e:
                print(f"[State] Error loading state: {e}. Using default state.")
        else:
            print(f"[State] No state file found. Using default state.")

    def save_state(self):
        """Сохраняет состояние в файл."""
        try:
            with open(STATE_FILE, 'w', encoding='utf-8') as f:
                json.dump(self._state.__dict__, f, indent=4)
            print(f"[State] State saved successfully to {STATE_FILE}.")
        except Exception as e:
            print(f"[State] Error saving state: {e}")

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

class Memory:
    """Управляет историей и задачами (имитация SQLite)."""
    def __init__(self):
        self._history: List[Message] = []
        self._tasks: List[str] = []
        print("[Memory] Initialized database connection (simulated).")
        self.load_history()
        self.load_tasks()

    def load_history(self):
        """Загружает историю из файла."""
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self._history = [Message.from_dict(item) for item in data]
                    print(f"[Memory] History loaded successfully from {HISTORY_FILE}.")
            except Exception as e:
                print(f"[Memory] Error loading history: {e}. Starting with empty history.")
        else:
            print(f"[Memory] No history file found. Starting with empty history.")

    def save_history(self):
        """Сохраняет историю в файл."""
        try:
            history_dicts = [msg.to_dict() for msg in self._history]
            with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
                json.dump(history_dicts, f, indent=4)
            print(f"[Memory] History saved successfully to {HISTORY_FILE}.")
        except Exception as e:
            print(f"[Memory] Error saving history: {e}")

    def save_message(self, message: Message):
        """Сохраняет сообщение в историю."""
        self._history.append(message)
        self.save_history()

    def load_history(self, limit: int = 5) -> List[Message]:
        """Загружает последние N сообщений."""
        return self._history[-limit:]

    def load_tasks(self) -> List[str]:
        """Загружает активные задачи."""
        if os.path.exists(TASKS_FILE):
            try:
                with open(TASKS_FILE, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                print(f"[Memory] Error loading tasks: {e}. Starting with empty tasks.")
        return []

    def save_tasks(self):
        """Сохраняет активные задачи."""
        try:
            with open(TASKS_FILE, 'w', encoding='utf-8') as f:
                json.dump(self._tasks, f, indent=4)
            print(f"[Memory] Tasks saved successfully to {TASKS_FILE}.")
        except Exception as e:
            print(f"[Memory] Error saving tasks: {e}")
