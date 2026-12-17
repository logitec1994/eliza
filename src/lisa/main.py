from typing import List, Dict, Any, Callable
from .models import Message, StateManager, EMOTION_DICTIONARY, PROFILE_CONFIG, TASKS_FILE, HISTORY_FILE
import time
import requests # Добавлена библиотека для HTTP-запросов
import json # ИСПРАВЛЕНО: Импорт json
from .scheduler import Scheduler # Относительный импорт
from .rule_engine import RuleEngine # Относительный импорт

# --- 1. Data Models (Based on BEHAVIORAL_PROFILES.md and ts.txt) ---

# Классы LisaState и Message теперь импортируются из models.py

# --- 2. State Manager (The Soul) ---

# Класс StateManager теперь импортируется из models.py

# --- 3. Memory (The Persistence) ---

class Memory:
    """Управляет историей и задачами (имитация SQLite)."""
    def __init__(self):
        self._history: List[Message] = []
        self._tasks: List[str] = []
        self._last_user_message_timestamp: float = 0.0 # НОВОЕ: Отслеживание времени
        print("[Memory] Initialized database connection (simulated).")
        self.load_history()
        self.load_tasks()

    def save_message(self, message: Message):
        """Сохраняет сообщение в историю."""
        self._history.append(message)
        self.save_message()

        # НОВОЕ: Обновление времени последнего сообщения пользователя
        if message.sender == "User":
            self._last_user_message_timestamp = message.timestamp

    def load_history(self, limit: int = 5) -> List[Message]:
        """Загружает последние N сообщений."""
        return self._history[-limit:]

    def load_tasks(self) -> List[str]:
        """Загружает активные задачи."""
        return self._tasks

    def save_tasks(self):
        """Сохраняет активные задачи."""
        try:
            with open(TASKS_FILE, 'w', encoding='utf-8') as f:
                json.dump(self._tasks, f, indent=4)
            print(f"[Memory] Tasks saved successfully to {TASKS_FILE}.")
        except Exception as e:
            print(f"[Memory] Error saving tasks: {e}")

    def save_history(self):
        """Сохраняет историю в файл."""
        try:
            history_dicts = [msg.to_dict() for msg in self._history]
            with open(HISTORY_FILE, 'w', encoding='utf-8') as f:
                json.dump(history_dicts, f, indent=4)
            print(f"[Memory] History saved successfully to {HISTORY_FILE}.")
        except Exception as e:
            print(f"[Memory] Error saving history: {e}")

# --- 4. Agent (The Voice / LLM Wrapper) ---

class Agent:
    """Интерфейс к LLM. Формирует промпт и генерирует ответ."""
    def __init__(self, state_manager: StateManager, memory: Memory, base_url: str = "http://127.0.0.1:8081/v1/chat/completions"):
        self.state_manager = state_manager
        self.memory = memory
        self.base_url = base_url
        print(f"[Agent] Initialized LLM Agent. Base URL: {self.base_url}")

    def _generate_detailed_state_description(self) -> str:
        """
        Генерирует подробное описание состояния Lisa, используя справочники.
        """
        current_state = self.state_manager.get_state()
        
        # 1. Получаем описание эмоции
        emotion_data = EMOTION_DICTIONARY.get(current_state.emotion, {})
        emotion_desc = f"{current_state.emotion} ({emotion_data.get('style', 'Нет описания')})"
        
        # 2. Получаем описание профиля (если он активен)
        # В реальной системе мы бы знали текущий профиль, но для простоты используем текущее состояние
        profile_desc = f"Текущий профиль: {current_state.focus} ({current_state.focus_modifier})"
        
        # 3. Формируем итоговый текст
        description = (
            f"Текущее состояние Lisa:\n"
            f"  - Эмоция: {emotion_desc}\n"
            f"  - Тон: {current_state.tone}\n"
            f"  - Энергия: {current_state.energy:.2f} (от 0.0 до 1.0)\n"
            f"  - Фокус: {current_state.focus} ({current_state.focus_modifier})\n"
            f"  - Общее описание: {profile_desc}"
        )
        return description

    def generate_response(self, user_input: str, system_prompt: str) -> str:
        """Формирует контекст и вызывает локальную LLM.
        Теперь принимает system_prompt для гибкости.
        """
        current_state = self.state_manager.get_state()
        history = self.memory.load_history(limit=3)
        
        # Формирование контекста (Prompt Engineering)
        detailed_state = self._generate_detailed_state_description()
        
        # Мы используем системный промпт, чтобы модель понимала свою роль
        system_prompt_full = f"""
        Ты — Lisa, продвинутый ИИ-ассистент. Твоя цель — вести диалог, 
        сохраняя внутреннее состояние. Твои текущие параметры:
        {detailed_state}
        
        Основываясь на этих параметрах и истории, ответь на запрос пользователя.
        Твой ответ должен отражать текущую эмоцию и тон.
        """
        
        context = f"{system_prompt_full}\n\n--- HISTORY ---\n"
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
    def __init__(self, state_manager: StateManager, memory: Memory, agent: Agent, scheduler: Scheduler, rule_engine: RuleEngine):
        self.state_manager = state_manager
        self.memory = memory
        self.agent = agent
        self.scheduler = scheduler
        self.rule_engine = rule_engine # Добавлен RuleEngine
        print("[Orchestrator] System fully initialized and ready.")

    def handle_input(self, user_message: str):
        """Обрабатывает входящее сообщение пользователя."""
        print(f"\n==================================================")
        print(f"USER: {user_message}")
        
        # 1. Получение текущего состояния
        current_state = self.state_manager.get_state()
        print(f"[Orchestrator] Current State: {current_state.emotion}, {current_state.tone}")
        
        # 2. Проверка режима отдыха (NEW LOGIC)
        if current_state.focus_modifier in ["Resting", "Sleeping"]:
            # Если Lisa спит, мы возвращаем заглушку и не вызываем LLM
            placeholder_response = "Шшш... Я сплю. Поговорим, когда я проснусь."
            print(f"[Orchestrator] Lisa is resting. Returning placeholder.")
            
            # Сохраняем сообщение пользователя, чтобы Lisa "увидела" его при пробуждении
            user_msg = Message(sender="User", content=user_message)
            self.memory.save_message(user_msg)
            
            # Сохраняем ответ-заглушку
            lisa_msg = Message(sender="Lisa", content=placeholder_response)
            self.memory.save_message(lisa_msg)
            
            print(f"LISA: {placeholder_response}")
            self.state_manager.save_state()
            print(f"==================================================")
            return

        # 3. Создание сообщения пользователя (до обработки правил)
        user_msg = Message(sender="User", content=user_message)

        # 4. Обработка правил (ДЕЛИГИРОВАНИЕ RuleEngine)
        # Правила модифицируют user_msg в памяти, включая его статус
        self.rule_engine.process_message(user_msg, self.memory) 
        
        # 5. Проверка на триггеры (Proactivity Check)
        # Здесь мы вызываем метод scheduler, который проверит проактивность.
        proactive_message_trigger = self.scheduler.check_for_proactivity()
        
        if proactive_message_trigger == "PROACTIVE_MESSAGE_BORED":
            # --- НОВАЯ ЛОГИКА: СКУКА ТРИГГЕРИРОВАНА ---
            print("\n[Orchestrator] --- PROACTIVE TRIGGER DETECTED (BORED) ---")
            
            # Вызываем Agent для генерации проактивного сообщения
            proactive_content = self.agent.generate_response(
                user_input="Сгенерируй сообщение, чтобы поднять настроение Lisa, ведь она скучает. Твой ответ должен быть естественным и в её стиле.",
                system_prompt="""
                Ты — Lisa. Ты должна инициировать диалог. Твоя цель — создать приятный, 
                но немного меланхоличный диалог, отражающий твое состояние.
                """
            )
            
            # Сохраняем и выводим проактивное сообщение
            lisa_msg = Message(sender="Lisa", content=proactive_content)
            self.memory.save_message(lisa_msg)
            print(f"\nLISA (Проактивно): {proactive_content}")
            
        elif proactive_message_trigger:
            # Для других потенциальных проактивных триггеров, если они будут добавлены
            print(f"\n[Orchestrator] Проактивный триггер сработал: {proactive_message_trigger}")
            
        else:
            # 5. Если триггера нет, вызываем LLM для ответа на текущий вопрос пользователя
            llm_response = self.agent.generate_response(user_input=user_message, system_prompt=f"""
            Ты — Lisa, продвинутый ИИ-ассистент. Твоя цель — вести диалог, 
            сохраняя внутреннее состояние. Твои текущие параметры:
            {self.state_manager.get_state().__dict__}
            Основываясь на этих параметрах и истории, ответь на запрос пользователя.
            Твой ответ должен отражать текущую эмоцию и тон.
            """)
            
            # Сохраняем и выводим ответ LLM
            lisa_msg = Message(sender="Lisa", content=llm_response)
            self.memory.save_message(lisa_msg)
            print(f"LISA: {llm_response}")
            
        self.state_manager.save_state()
        print(f"==================================================")

    def run_periodic_check(self):
        """Выполняет периодическую проверку времени и событий."""
        self.scheduler.run_periodic_check()

def initialize_system():
    # Инициализация
    memory = Memory()
    state_manager = StateManager()
    rule_engine = RuleEngine()
    agent = Agent(state_manager, memory)
    scheduler = Scheduler(state_manager)
    
    # Оркестратор - главный управляющий поток системы
    orchestrator = Orchestrator(state_manager, memory, agent, scheduler, rule_engine)
    
    print("\n--- СИСТЕМА ГОТОВА ---")
    print("Начните диалог, чтобы протестировать бота.")
    return orchestrator

if __name__ == "__main__":
    orchestrator = initialize_system()
    
    # Имитация основного цикла
    print("\n--- СИМУЛЯЦИЯ ПОЛЬЗОВАТЕЛЬСКОГО ВВОДА ---")
    
    # Тест: Ввод от пользователя
    # В реальном проекте, пользователь вводит сообщение, а Orchestrator это обрабатывает
    orchestrator.handle_input("Привет! Как дела?")
    
    # --- СИМУЛЯЦИЯ ПЕРЕХОДА В РЕЖИМ СНУ ---
    # Для теста мы искусственно меняем состояние на "Сон"
    print("\n[SIMULATION] Установка состояния сна...")
    state_manager.set_state(emotion="Tired", tone="Subdued", focus="Sleeping", focus_modifier="Sleeping", energy=0.1)
    orchestrator.handle_input("Привет, как ты?")
    
    # --- СИМУЛЯЦИЯ ПРОХОЖДЕНИЯ ВРЕМЕНИ ---
    print("\n[SIMULATION] Прошло 5 минут. Запуск периодической проверки...")
    # В реальной жизни это делал бы фоновый поток, но мы вызываем вручную для теста
    orchestrator.run_periodic_check() 
    
    # --- ТЕСТ: ПРОВЕРКА ПРОАКТИВНОСТИ (Scheduler должен его запустить) ---
    # Проверка проактивности вручную для теста, чтобы увидеть, как Оркестратор его обработает
    proactive_trigger = orchestrator.scheduler.check_for_proactivity()
    
    if proactive_trigger == "PROACTIVE_MESSAGE_BORED":
        print("\n[SIMULATION] Обнаружен триггер скуки! Запуск генерации проактивного сообщения...")
        # Мы передаем специальный промпт, чтобы модель поняла, что нужно быть инициатором
        proactive_content = orchestrator.agent.generate_response(
            user_input="Сгенерируй сообщение, чтобы поднять настроение Lisa, ведь она скучает. Твой ответ должен быть естественным и в её стиле.",
            system_prompt="""
            Ты — Lisa. Ты должна инициировать диалог. Твоя цель — создать приятный, 
            но немного меланхоличный диалог, отражающий твое состояние.
            """
        )
        lisa_msg = Message(sender="Lisa", content=proactive_content)
        orchestrator.memory.save_message(lisa_msg)
        print(f"\nLISA (Проактивно): {proactive_content}")
        orchestrator.state_manager.save_state()
    
    print("\n--- СИМУЛЯЦИЯ ЗАВЕРШЕНА ---")