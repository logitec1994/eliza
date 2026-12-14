import time
from typing import Callable, Dict, Any
from .models import StateManager # ИСПРАВЛЕН: Импорт из нового модуля

class Scheduler:
    """
    Отвечает за мониторинг времени и автоматическое применение 
    временных профилей (Слой 4).
    """
    def __init__(self, state_manager):
        self.state_manager = state_manager
        # Словарь для хранения временных профилей: {start_hour: (end_hour, profile_name)}
        # В реальной системе это загружалось бы из конфигурации.
        self.time_profiles: Dict[int, tuple[int, str]] = {
            0: (6, "DeepNight"),
            6: (10, "EarlyMorning"),
            10: (18, "PeakDay"),
            18: (23, "Evening")
        }
        self.current_profile_name = "DeepNight"
        print("[Scheduler] Initialized. Monitoring time for profile changes.")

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
            
            # Здесь должна быть сложная логика, которая берет базовые статы 
            # из BEHAVIORAL_PROFILES.md и применяет их как "эффект"
            self.state_manager.apply_profile_baseline(new_profile_name)
            
    def run_periodic_check(self):
        """Метод, который вызывается в цикле (имитация)."""
        self.check_and_apply_profile()
