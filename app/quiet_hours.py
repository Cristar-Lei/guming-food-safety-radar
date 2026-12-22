from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .schedule_logic import parse_time_of_day


@dataclass(frozen=True)
class QuietWindow:
    start: datetime
    end: datetime

    @property
    def key(self) -> str:
        return self.start.strftime("%Y%m%dT%H%M")

    @property
    def label(self) -> str:
        return f"{self.start:%H:%M}-{self.end:%H:%M}"


def active_window(now: datetime, start_value, end_value) -> QuietWindow | None:
    """返回当前所处的静默时段；支持 22:00-08:00 这类跨午夜配置。"""
    try:
        start_time = parse_time_of_day(start_value)
        end_time = parse_time_of_day(end_value)
    except (TypeError, ValueError):
        return None
    if start_time == end_time:
        return None
    current = now.timetz().replace(tzinfo=None) if now.tzinfo else now.time()
    if start_time < end_time:
        if start_time <= current < end_time:
            start = datetime.combine(now.date(), start_time, tzinfo=now.tzinfo)
            end = datetime.combine(now.date(), end_time, tzinfo=now.tzinfo)
            return QuietWindow(start=start, end=end)
        return None
    if current >= start_time:
        start = datetime.combine(now.date(), start_time, tzinfo=now.tzinfo)
        end = datetime.combine(now.date() + timedelta(days=1), end_time, tzinfo=now.tzinfo)
        return QuietWindow(start=start, end=end)
    if current < end_time:
        start = datetime.combine(now.date() - timedelta(days=1), start_time, tzinfo=now.tzinfo)
        end = datetime.combine(now.date(), end_time, tzinfo=now.tzinfo)
        return QuietWindow(start=start, end=end)
    return None
