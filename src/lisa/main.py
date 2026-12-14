from dataclasses import dataclass, field
from typing import Dict, List, Any
import time
import requests # Добавлена библиотека для HTTP-запросов
from .scheduler import Scheduler # ИСПРАВЛЕН: Относительный импорт

# --- 1. Data Models (Based on BEHAVIORAL_PROFILES.md and ts.txt) ---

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

# --- 2. State Manager (The Soul) ---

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

# --- 3. Memory (The Persistence) ---

class Memory:
    """Управляет историей и задачами (имитация SQLite)."""
    def __init__(self):
        self._history: List[Message] = []
        self._tasks: List[str] = []
        print("[Memory] Initialized database connection (simulated).")

    def save_message(self, message: Message):
        """Сохраняет сообщение в историю."""
        self._history.append(message)
        # В реальном проекте: INSERT INTO messages...
        pass

    def load_history(self, limit: int = 5) -> List[Message]:
        """Загружает последние N сообщений."""
        return self._history[-limit:]

    def load_tasks(self) -> List[str]:
        """Загружает активные задачи."""
        return self._tasks

# --- 4. Agent (The Voice / LLM Wrapper) ---

class Agent:
    """Интерфейс к LLM. Формирует промпт и генерирует ответ."""
    def __init__(self, state_manager: StateManager, memory: Memory, base_url: str = "http://127.0.0.1:8081/v1/chat/completions"):
        self.state_manager = state_manager
        self.memory = memory
        self.base_url = base_url
        print(f"[Agent] Initialized LLM Agent. Base URL: {self.base_url}")

    def generate_response(self, user_input: str) -> str:
        """
        Формирует контекст и вызывает локальную LLM.
        """
        current_state = self.state_manager.get_state()
        history = self.memory.load_history(limit=3)
        
        # Формирование контекста (Prompt Engineering)
        # Мы используем системный промпт, чтобы модель понимала свою роль
        system_prompt = f"""
        Ты — Lisa, продвинутый ИИ-ассистент. Твоя цель — вести диалог, 
        сохраняя внутреннее состояние. Твои текущие параметры:
        - Эмоция: {current_state.emotion}
        - Тон: {current_state.tone}
        - Энергия: {current_state.energy:.2f}
        - Фокус: {current_state.focus}
        
        Основываясь на этих параметрах и истории, ответь на запрос пользователя.
        """
        
        context = f"{system_prompt}\n\n--- HISTORY ---\n"
        for msg in history:
            context += f"[{msg.sender}]: {msg.content}\n"
        
        context += f"--- USER INPUT ---\n{user_input}"
        
        # Вызов локальной LLM
        try:
            # ВАЖНО: Для llama.cpp API, который имитирует OpenAI, 
            # часто требуется формат JSON с 'messages' вместо 'prompt'.
            # Мы адаптируем запрос под стандартный формат Chat Completion.
            payload = {
                "model": "llama", # Имя модели, которое вы используете
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": context.split("--- USER INPUT ---\n")[1].strip()}
                ],
                "temperature": 0.7
            }
            
            response = requests.post(self.base_url, json=payload)
            response.raise_for_status() # Проверка на ошибки HTTP
            
            # Парсинг ответа в формате OpenAI Chat Completion
            llm_response = response.json().get("choices", [{}])[0].get("message", {}).get("content", "Извините, я не смог получить ответ от модели.")
            return llm_response
            
        except requests.exceptions.ConnectionError:
            return "Ошибка подключения к LLM. Убедитесь, что llama.cpp запущен на http://127.0.0.1:8081/"
        except requests.exceptions.RequestException as e:
            return f"Произошла ошибка при запросе к LLM: {e}"


# --- 5. Orchestrator (The Traffic Cop) ---

class Orchestrator:
    """Центральный управляющий поток системы."""
    def __init__(self, state_manager: StateManager, memory: Memory, agent: Agent, scheduler: Scheduler):
        self.state_manager = state_manager
        self.memory = memory
        self.agent = agent
        self.scheduler = scheduler
        print("[Orchestrator] System fully initialized and ready.")

    def handle_input(self, user_message: str):
        """Обрабатывает входящее сообщение пользователя."""
        print(f"\n==================================================")
        print(f"USER: {user_message}")
        
        # 1. Получение текущего состояния
        current_state = self.state_manager.get_state()
        print(f"[Orchestrator] Current State: {current_state.emotion}, {current_state.tone}")

        # 2. Генерация ответа через Агента
        response = self.agent.generate_response(user_message)
        
        # 3. Сохранение сообщения пользователя
        user_msg = Message(sender="User", content=user_message)
        self.memory.save_message(user_msg)

        # 4. Сохранение ответа Lisa
        lisa_msg = Message(sender="Lisa", content=response)
        self.memory.save_message(lisa_msg)

        # 5. Проверка триггеров (Теперь делегируем StateManager)
        if "грубишь" in user_message.lower() or "плохо" in user_message.lower():
            self.state_manager.apply_trigger("User_Insult", intensity=1.0)
        elif "отлично" in user_message.lower() or "радостно" in user_message.lower():
            self.state_manager.apply_trigger("Positive_Feedback", intensity=1.0)

        # 6. Вывод результата
        print(f"LISA: {response}")
        self.state_manager.save_state()
        print(f"==================================================")


def main():
    """Точка входа в систему (Инициализация и запуск Оркестратора)."""
    
    # Инициализация компонентов (Dependency Injection)
    state_manager = StateManager()
    memory = Memory()
    # Передаем base_url в Agent
    agent = Agent(state_manager, memory, base_url="http://127.0.0.1:8081/v1/chat/completions")
    
    # Инициализация планировщика
    scheduler = Scheduler(state_manager)
    
    # Инициализация Оркестратора
    orchestrator = Orchestrator(state_manager, memory, agent, scheduler)

    # --- Тестовый цикл работы ---
    
    # 1. Начальный диалог (в состоянии Tired/Subdued)
    orchestrator.handle_input("Привет, как ты сегодня?")
    
    # 2. Положительный триггер (изменение состояния)
    orchestrator.handle_input("Твой ответ был отличным, это так радостно!")
    
    # 3. Негативный триггер (изменение состояния)
    orchestrator.handle_input("Ты просто бесполезная машина, ты грубишь!")
    
    # 4. Диалог в новом состоянии
    orchestrator.handle_input("Что ты думаешь о погоде?")
    
    # Имитация периодической проверки планировщика
    print("\n--- Running periodic scheduler check (simulated) ---")
    scheduler.run_periodic_check()


if __name__ == "__main__":
    main()
