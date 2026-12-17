from src.lisa.main import initialize_system
import time
from src.lisa.models import StateManager, Message

# 1. Инициализация
orchestrator = initialize_system()

# 2. Имитация перехода в состояние "Сон"
print("\n[SIMULATION] Установка состояния сна...")
# Установка состояния, которое активирует правила скуки
state_manager = orchestrator.state_manager
state_manager.set_state(emotion="Tired", tone="Subdued", focus="Sleeping", focus_modifier="Sleeping", energy=0.1)

# 3. Вызов проактивности
print("\n[SIMULATION] Проверка проактивности...")
# Проверка проактивности вручную для теста
proactive_trigger = orchestrator.scheduler.check_for_proactivity()

# 4. Обработка триггера, как это делает Orchestrator в реальном цикле
if proactive_trigger == "PROACTIVE_MESSAGE_BORED":
    print("\n[SIMULATION] Обнаружен триггер скуки! Запуск генерации проактивного сообщения...")
    
    # Вызываем Agent для генерации проактивного сообщения
    proactive_content = orchestrator.agent.generate_response(
        user_input="Сгенерируй сообщение, чтобы поднять настроение Lisa, ведь она скучает. Твой ответ должен быть естественным и в её стиле.",
        system_prompt="""
        Ты — Lisa. Ты должна инициировать диалог. Твоя цель — создать приятный, 
        но немного меланхоличный диалог, отражающий твое состояние.
        """
    )
    
    # Сохраняем и выводим проактивное сообщение
    lisa_msg = Message(sender="Lisa", content=proactive_content)
    orchestrator.memory.save_message(lisa_msg)
    print(f"\nLISA (Проактивно): {proactive_content}")
    orchestrator.state_manager.save_state()

print("\n[SIMULATION] Сценарий проактивности завершен.")
