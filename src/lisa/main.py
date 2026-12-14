from dataclasses import dataclass, field
from typing import Dict, List, Any
import time
import requests # Добавлена библиотека для HTTP-запросов
import json # ИСПРАВЛЕНО: Импорт json
from .scheduler import Scheduler # Относительный импорт
from .rule_engine import RuleEngine # Относительный импорт
from .models import Message, StateManager, EMOTION_DICTIONARY, PROFILE_CONFIG, TASKS_FILE, HISTORY_FILE # ИСПРАВЛЕНО: Импорт HISTORY_FILE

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
        self.save_history()
        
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

    def generate_response(self, user_input: str) -> str:
        """
        Формирует контекст и вызывает локальную LLM.
        """
        current_state = self.state_manager.get_state()
        history = self.memory.load_history(limit=3)
        
        # Формирование контекста (Prompt Engineering)
        detailed_state = self._generate_detailed_state_description()
        
        # Мы используем системный промпт, чтобы модель понимала свою роль
        system_prompt = f"""
        Ты — Lisa, продвинутый ИИ-ассистент. Твоя цель — вести диалог, 
        сохраняя внутреннее состояние. Твои текущие параметры:
        {detailed_state}
        
        Основываясь на этих параметрах и истории, ответь на запрос пользователя.
        Твой ответ должен отражать текущую эмоцию и тон.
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

        # 5. Сохранение сообщения пользователя (теперь с присвоенным статусом)
        self.memory.save_message(user_msg)

        # 6. Генерация ответа через Агента (только если Lisa активна)
        response = self.agent.generate_response(user_message)
        
        # 7. Сохранение ответа Lisa
        lisa_msg = Message(sender="Lisa", content=response)
        self.memory.save_message(lisa_msg)

        # 8. Вывод результата
        print(f"LISA: {response}")
        self.state_manager.save_state()
        print(f"==================================================")

    def check_proactivity(self):
        """
        Проверяет, есть ли у Lisa внутренний повод для сообщения.
        """
        proactive_message = self.scheduler.check_for_proactivity()
        
        if proactive_message:
            # --- НОВАЯ ЛОГИКА ВЫВОДА ---
            # Вычисляем время, когда это сообщение должно быть доставлено (текущее + 5 минут)
            delay_seconds = 5 * 60
            future_time = time.time() + delay_seconds
            future_time_str = time.strftime("%H:%M:%S", time.localtime(future_time))
            
            # Формируем заголовок с временем
            proactive_header = f"LISA (Proactive at {future_time_str}): "
            
            print(f"\n[Orchestrator] --- PROACTIVE TRIGGER DETECTED ---")
            # Обрабатываем проактивное сообщение как обычный диалог
            proactive_msg = Message(sender="System", content=proactive_message)
            self.memory.save_message(proactive_msg)
            
            # Генерируем ответ от Lisa на это внутреннее событие
            response = self.agent.generate_response(proactive_message)
            
            # Сохраняем и выводим
            lisa_msg = Message(sender="Lisa", content=response)
            self.memory.save_message(lisa_msg)
            print(f"{proactive_header}{response}")
            self.state_manager.save_state()
            print(f"==================================================")


def main():
    """Точка входа в систему (Инициализация и запуск Оркестратора)."""
    
    # Инициализация компонентов (Dependency Injection)
    state_manager = StateManager()
    memory = Memory()
    agent = Agent(state_manager, memory, base_url="http://127.0.0.1:8081/v1/chat/completions")
    
    # Инициализация планировщика
    scheduler = Scheduler(state_manager)
    
    # Инициализация Движка Правил
    rule_engine = RuleEngine(state_manager, memory) # ИСПРАВЛЕНО: Передаем Memory
    
    # Инициализация Оркестратора
    orchestrator = Orchestrator(state_manager, memory, agent, scheduler, rule_engine)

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
    
    # 5. Проверка проактивности после всех действий
    orchestrator.check_proactivity()


if __name__ == "__main__":
    main()
