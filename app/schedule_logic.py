from __future__ import annotations

from datetime import datetime, time, timedelta


def parse_time_of_day(value) -> time:
    if isinstance(value, time):
        return value.replace(tzinfo=None)
    if isinstance(value, timedelta):
        total = int(value.total_seconds()) % 86400
        return time(total // 3600, (total % 3600) // 60, total % 60)
    text = str(value).strip()
    parts = text.split(":")
    if len(parts) not in (2, 3):
        raise ValueError(f"非法时间: {value}")
    numbers = [int(part) for part in parts]
    while len(numbers) < 3:
        numbers.append(0)
    return time(numbers[0], numbers[1], numbers[2])


def time_text(value) -> str:
    return parse_time_of_day(value).strftime("%H:%M")


def schedule_due_at(now: datetime, value, catchup_seconds: int = 600) -> datetime:
    tod = parse_time_of_day(value)
    due = datetime.combine(now.date(), tod, tzinfo=now.tzinfo)
    return due


def is_schedule_due(now: datetime, value, catchup_seconds: int = 600) -> bool:
    due = schedule_due_at(now, value, catchup_seconds)
    return due <= now < due + timedelta(seconds=max(0, catchup_seconds))


def is_schedule_reached(now: datetime, value) -> bool:
    """当天到达计划时间后即视为待执行；调用方用按日唯一键避免重复。"""
    return now >= schedule_due_at(now, value)

