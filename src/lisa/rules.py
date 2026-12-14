from typing import Callable, List, Dict, Any
from .models import Message, StateManager

# Определяем типы для удобства
Condition = Callable[[Message], bool]
Effect = Callable[[StateManager], None]

def condition_insult(message: Message) -> bool:
    """Проверяет, содержит ли сообщение оскорбления."""
    return "грубишь" in message.content.lower() or "плохо" in message.content.lower()

def effect_insult(state_manager: StateManager):
    """Применяет эффект: Lisa злится."""
    state_manager.apply_trigger("User_Insult", intensity=1.0)

def condition_positive(message: Message) -> bool:
    """Проверяет, содержит ли сообщение положительный отзыв."""
    return "отлично" in message.content.lower() or "радостно" in message.content.lower()

def effect_positive(state_manager: StateManager):
    """Применяет эффект: Lisa радуется и заряжается энергией."""
    state_manager.apply_trigger("Positive_Feedback", intensity=1.0)

# Список всех правил. Каждый элемент - это кортеж (имя, условие, эффект).
# Эффект принимает StateManager в качестве аргумента.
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
    }
]
