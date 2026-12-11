
from datetime import datetime
from zoneinfo import ZoneInfo


class TimeProvider:
    def __init__(self, timezone: str) -> None:
        self._timezone = ZoneInfo(timezone)

    def get_current_time(self) -> datetime:
        return datetime.now(self._timezone)

    def get_temporal_context(
        self,
        periods: dict[str, dict[str, str]],
    ) -> dict[str, str]:
        now = self.get_current_time()
        current_time = now.strftime("%H:%M")

        for period_name, boundaries in periods.items():
            start = boundaries["start"]
            end = boundaries["end"]

            if start <= end:
                matches = start <= current_time <= end
            else:
                # Period crosses midnight.
                matches = current_time >= start or current_time <= end

            if matches:
                return {
                    "datetime": now.isoformat(),
                    "date": now.strftime("%Y-%m-%d"),
                    "time": current_time,
                    "weekday": now.strftime("%A"),
                    "period": period_name,
                }

        raise ValueError(
            f"No temporal period defined for {current_time}"
        )
