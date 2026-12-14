from typing import Callable, List, Dict, Any
from .models import Message, StateManager
import time # Импорт time для проверки времени

# КОНФИГУРАЦИЯ: Время в секундах (3 часа = 3 * 60 * 60 = 10800 секунд)
BOREDOM_THRESHOLD_SECONDS = 10800 

# Определяем типы для удобства
Condition = Callable[[Message, Any], bool] # Теперь условие принимает Memory
Effect = Callable[[StateManager, Message], None]

def condition_insult(message: Message, memory: Any) -> bool:
    """Проверяет, содержит ли сообщение оскорбления."""
    return "грубишь" in message.content.lower() or "плохо" in message.content.lower()

def effect_insult(state_manager: StateManager, message: Message):
    """Применяет эффект: Lisa злится."""
    state_manager.apply_trigger("User_Insult", intensity=1.0)

def condition_positive(message: Message, memory: Any) -> bool:
    """Проверяет, содержит ли сообщение положительный отзыв."""
    return "отлично" in message.content.lower() or "радостно" in message.content.lower()

def effect_positive(state_manager: StateManager, message: Message):
    """Применяет эффект: Lisa радуется и заряжается энергией."""
    state_manager.apply_trigger("Positive_Feedback", intensity=1.0)

def condition_boredom(message: Message, memory: Any) -> bool:
    """
    Проверяет, прошло ли достаточно времени с последнего сообщения пользователя.
    """
    time_since_last_user_message = time.time() - memory._last_user_message_timestamp
    return time_since_last_user_message >= BOREDOM_THRESHOLD_SECONDS

def effect_boredom(state_manager: StateManager, message: Message):
    """Применяет эффект: Lisa становится скучающей."""
    state_manager.apply_trigger("Boredom_Trigger", intensity=1.0)

def condition_classify_message(message: Message, memory: Any) -> bool:
    """
    Проверяет, нужно ли использовать LLM для классификации сообщения.
    """
    # Мы запускаем классификацию для всех сообщений, чтобы определить статус
    return True

def effect_classify_message(state_manager: StateManager, message: Message):
    """
    Использует LLM для присвоения статуса сообщению.
    """
    # В реальном проекте здесь будет вызов LLM для классификации.
    # Для прототипа мы имитируем классификацию.
    
    # Имитация: если сообщение содержит "беда", оно urgent.
    if "беда" in message.content.lower():
        message.status = "urgent"
    elif "погода" in message.content.lower():
        message.status = "can_wait" # ИСПРАВЛЕНО: Убеждаемся, что статус устанавливается
    elif "как дела" in message.content.lower():
        message.status = "standard"
    else:
        message.status = "standard"
    
    print(f"[RuleEngine] Message classified as: {message.status}")

# Список всех правил. Каждый элемент - это кортеж (имя, условие, эффект).
# Условие теперь принимает Memory.
RULES: List[Dict[str, Any]] = [
    {
        "name": "User_Insult_Rule",
        "condition": condition_insult,
        "effect": effect_insult
    },
    {
        "name": "Positive_Feedback_Rule",
        "condition": condition_positive,
        "effect": effect_positive
    },
    {
        "name": "Boredom_Rule",
        "condition": condition_boredom,
        "effect": effect_boredom
    },
    {
        "name": "Message_Classification_Rule",
        "condition": condition_classify_message,
        "effect": effect_classify_message
    }
]
