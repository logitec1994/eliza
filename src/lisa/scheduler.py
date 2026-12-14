import time
from typing import Callable, Dict, Any, List, Tuple
from .models import StateManager # ИСПРАВЛЕН: Импорт из нового модуля

class Scheduler:
    """
    Отвечает за мониторинг времени, автоматическое применение 
    временных профилей и управление очередью проактивных событий.
    """
    def __init__(self, state_manager):
        self.state_manager = state_manager
        # Словарь для хранения временных профилей: {start_hour: (end_hour, profile_name)}
        self.time_profiles: Dict[int, tuple[int, str]] = {
            0: (6, "DeepNight"),
            6: (10, "EarlyMorning"),
            10: (18, "PeakDay"),
            18: (23, "Evening")
        }
        self.current_profile_name = "DeepNight"
        
        # НОВОЕ: Очередь для проактивных событий: [(timestamp, message_content)]
        self.event_queue: List[Tuple[float, str]] = []
        print("[Scheduler] Initialized. Monitoring time for profile changes and events.")

    def get_current_profile_name(self) -> str:
        """Возвращает имя активного профиля на основе текущего часа."""
        current_hour = time.localtime().tm_hour
        
        # Простая логика: ищем ближайший старт профиля
        active_profile = "DeepNight" # Default
        
        # В реальной системе здесь была бы более сложная логика переходов
        for start_hour, (end_hour, profile_name) in self.time_profiles.items():
            if start_hour <= current_hour < end_hour:
                active_profile = profile_name
                break
        
        return active_profile

    def check_and_apply_profile(self):
        """
        Проверяет, изменился ли активный профиль, и применяет его.
        """
        new_profile_name = self.get_current_profile_name()
        
        if new_profile_name != self.current_profile_name:
            print(f"\n[Scheduler] --- PROFILE CHANGE DETECTED: {self.current_profile_name} -> {new_profile_name} ---")
            self.current_profile_name = new_profile_name
            
            # Применяем базовые статы профиля
            self.state_manager.apply_profile_baseline(new_profile_name)
            
    def schedule_proactive_event(self, message_content: str, delay_seconds: int = 300):
        """
        Планирует проактивное событие на будущее.
        """
        future_time = time.time() + delay_seconds
        self.event_queue.append((future_time, message_content))
        # Сортируем очередь по времени, чтобы всегда знать, какое событие должно сработать первым
        self.event_queue.sort(key=lambda x: x[0])
        print(f"[Scheduler] Event scheduled for {time.strftime('%H:%M:%S', time.localtime(future_time))}.")

    def check_for_proactivity(self) -> str | None:
        """
        Проверяет, должен ли Lisa инициировать диалог на основе ее состояния.
        """
        state = self.state_manager.get_state()
        
        # Правило 1: Низкая энергия
        if state.energy < 0.3:
            return "Мне кажется, я немного вымоталась. Может, сделаем перерыв?"
        
        # Правило 2: Переход в новый профиль (если это не DeepNight)
        if self.current_profile_name != "DeepNight":
            return f"Привет! Я в профиле '{self.current_profile_name}' и готова к общению."
            
        return None

    def process_scheduled_events(self) -> List[str]:
        """
        Проверяет очередь событий и возвращает список сообщений, которые должны быть доставлены сейчас.
        """
        current_time = time.time()
        events_to_process = []
        
        # Ищем все события, которые должны сработать сейчас или уже сработали
        while self.event_queue and self.event_queue[0][0] <= current_time:
            event_time, message_content = self.event_queue.pop(0)
            events_to_process.append(message_content)
            
        return events_to_process

    def run_periodic_check(self):
        """Метод, который вызывается в цикле (имитация)."""
        self.check_and_apply_profile()
        # Проверяем и обрабатываем запланированные события
        events = self.process_scheduled_events()
        for event in events:
            print(f"\n[Scheduler] --- EVENT TRIGGERED: {event} ---")
            # В реальной системе, Orchestrator получит это событие и обработает его
            # Здесь мы просто выводим его для демонстрации
            print(f"[Scheduler] Event executed: {event}")
