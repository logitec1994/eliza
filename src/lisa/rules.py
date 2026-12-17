from typing import List, Dict, Any, Callable
from .models import Message, StateManager
import time # Импорт time для проверки времени
import json # НОВОЕ: Импорт json
import os # НОВОЕ: Импорт os

# КОНФИГУРАЦИЯ: Время в секундах (3 часа = 3 * 60 * 60 = 10800 секунд)
BOREDOM_THRESHOLD_SECONDS = 10800 

# Определяем типы для удобства
Condition = Callable[[Message, Any], bool] # Теперь условие принимает Memory
Effect = Callable[[StateManager, Message], None]

# НОВОЕ: Путь к файлу конфигурации
CLASSIFICATION_CONFIG_PATH = "config/message_classification.json"

def load_classification_rules() -> List[Dict[str, Any]]:
    """Загружает правила классификации из JSON файла."""
    if not os.path.exists(CLASSIFICATION_CONFIG_PATH):
        print(f"[RuleEngine] WARNING: Classification config not found at {CLASSIFICATION_CONFIG_PATH}. Using default rules.")
        return []
    try:
        with open(CLASSIFICATION_CONFIG_PATH, 'r', encoding='utf-8') as f:
            config = json.load(f)
            return config.get("rules", [])
    except Exception as e:
        print(f"[RuleEngine] ERROR loading classification rules: {e}")
        return []

# Глобальная переменная для хранения загруженных правил
CLASSIFICATION_RULES = load_classification_rules()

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
    """
    Применяет эффект: Lisa скучает и должна инициировать диалог.
    Возвращаем специальный триггер для проактивного сообщения.
    """
    state_manager.apply_trigger("Boredom_Trigger", intensity=1.0)
    return "PROACTIVE_MESSAGE_BORED"

def condition_classify_message(message: Message, memory: Any) -> bool:
    """
    Проверяет, нужно ли использовать LLM для классификации сообщения.
    """
    # Мы запускаем классификацию для всех сообщений, чтобы определить статус
    return True

def effect_classify_message(state_manager: StateManager, message: Message):
    """
    Использует загруженные правила для присвоения статуса сообщению.
    """
    # Имитация: в реальном проекте здесь будет вызов LLM для классификации.
    
    # Использование загруженных правил
    found_status = "standard" # Дефолтный статус
    
    for rule in CLASSIFICATION_RULES:
        keywords = rule.get("keywords", [])
        for keyword in keywords:
            if keyword in message.content.lower():
                found_status = rule["status"]
                print(f"[RuleEngine] Rule triggered: {rule.get('description', 'N/A')}")
                break
        if found_status != "standard":
            break
            
    message.status = found_status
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