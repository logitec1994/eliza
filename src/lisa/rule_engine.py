from typing import Callable, List, Dict, Any
from .models import Message, StateManager # ИСПРАВЛЕН: Импорт из нового модуля

# Определяем тип для функции-условия и функции-эффекта
Condition = Callable[[Message], bool]
Effect = Callable[[], None]

class Rule:
    """
    Описывает одно правило: условие (trigger) и эффект (action).
    """
    def __init__(self, name: str, condition: Condition, effect: Effect):
        self.name = name
        self.condition = condition
        self.effect = effect

    def check(self, message: Message) -> bool:
        """Проверяет, соответствует ли сообщение условию правила."""
        return self.condition(message)

class RuleEngine:
    """
    Центральный движок, который хранит и выполняет правила.
    """
    def __init__(self, state_manager: StateManager):
        self.state_manager = state_manager
        self.rules: List[Rule] = self._initialize_rules()
        print("[RuleEngine] Initialized with defined rules.")

    def _initialize_rules(self) -> List[Rule]:
        """
        Инициализирует и возвращает список всех правил.
        Здесь мы определяем логику, которая ранее была в Orchestrator.
        """
        rules: List[Rule] = []

        # Правило 1: Пользователь грубит
        def condition_insult(message: Message) -> bool:
            return "грубишь" in message.content.lower() or "плохо" in message.content.lower()

        def effect_insult():
            self.state_manager.apply_trigger("User_Insult", intensity=1.0)

        rules.append(Rule(
            name="User_Insult_Rule",
            condition=condition_insult,
            effect=effect_insult
        ))

        # Правило 2: Пользователь дает положительный отзыв
        def condition_positive(message: Message) -> bool:
            return "отлично" in message.content.lower() or "радостно" in message.content.lower()

        def effect_positive():
            self.state_manager.apply_trigger("Positive_Feedback", intensity=1.0)

        rules.append(Rule(
            name="Positive_Feedback_Rule",
            condition=condition_positive,
            effect=effect_positive
        ))

        return rules

    def process_message(self, message: Message):
        """
        Прогоняет сообщение через все правила и выполняет сработавшие эффекты.
        """
        print(f"[RuleEngine] Checking {len(self.rules)} rules for message from {message.sender}...")
        
        for rule in self.rules:
            if rule.check(message):
                print(f"[RuleEngine] Rule triggered: {rule.name}")
                rule.effect()
