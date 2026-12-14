from typing import List, Dict, Any, Callable
from .models import Message, StateManager
from .rules import RULES # Импортируем правила из нового файла

class Rule:
    """
    Описывает одно правило: условие (trigger) и эффект (action).
    """
    def __init__(self, name: str, condition: Callable[[Message, Any], bool], effect: Callable[[StateManager], None]):
        self.name = name
        self.condition = condition
        self.effect = effect

class RuleEngine:
    """
    Центральный движок, который хранит и выполняет правила.
    """
    def __init__(self, state_manager: StateManager, memory: Any): # ИСПРАВЛЕНО: Добавлен Memory
        self.state_manager = state_manager
        self.memory = memory # ИСПРАВЛЕНО: Сохраняем ссылку на Memory
        self.rules: List[Rule] = self._initialize_rules()
        print("[RuleEngine] Initialized with defined rules.")

    def _initialize_rules(self) -> List[Rule]:
        """
        Инициализирует и возвращает список всех правил, 
        загружая их из конфигурации.
        """
        rules: List[Rule] = []
        for rule_config in RULES:
            rules.append(Rule(
                name=rule_config["name"],
                condition=rule_config["condition"],
                effect=rule_config["effect"]
            ))
        return rules

    def process_message(self, message: Message, memory: Any): # ИСПРАВЛЕНО: Добавлен Memory
        """
        Прогоняет сообщение через все правила и выполняет сработавшие эффекты.
        """
        print(f"[RuleEngine] Checking {len(self.rules)} rules for message from {message.sender}...")
        
        for rule in self.rules:
            # ИСПРАВЛЕНО: Передаем Memory в условие
            if rule.condition(message, memory):
                print(f"[RuleEngine] Rule triggered: {rule.name}")
                # Передаем StateManager в эффект, чтобы он мог изменить состояние
                rule.effect(self.state_manager)
