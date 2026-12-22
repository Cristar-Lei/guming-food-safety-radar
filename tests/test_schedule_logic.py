from __future__ import annotations

import unittest
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.schedule_logic import is_schedule_due, is_schedule_reached, parse_time_of_day, time_text


TZ = ZoneInfo("Asia/Shanghai")


class ScheduleLogicTest(unittest.TestCase):
    def test_due_inside_catchup_window(self) -> None:
        now = datetime(2026, 12, 6, 9, 0, 30, tzinfo=TZ)
        self.assertTrue(is_schedule_due(now, "09:00", 600))

    def test_not_due_after_catchup_window(self) -> None:
        now = datetime(2026, 12, 6, 9, 11, 0, tzinfo=TZ)
        self.assertFalse(is_schedule_due(now, "09:00", 600))

    def test_not_due_before_time(self) -> None:
        now = datetime(2026, 12, 6, 8, 59, 59, tzinfo=TZ)
        self.assertFalse(is_schedule_due(now, "09:00", 600))

    def test_reached_remains_true_after_the_configured_time(self) -> None:
        self.assertFalse(is_schedule_reached(datetime(2026, 12, 6, 22, 48, tzinfo=TZ), "22:49"))
        self.assertTrue(is_schedule_reached(datetime(2026, 12, 6, 22, 49, tzinfo=TZ), "22:49"))
        self.assertTrue(is_schedule_reached(datetime(2026, 12, 6, 23, 30, tzinfo=TZ), "22:49"))

    def test_parse_mysql_timedelta_and_string(self) -> None:
        self.assertEqual(parse_time_of_day(timedelta(hours=9, minutes=5)), time(9, 5))
        self.assertEqual(parse_time_of_day("09:05:00"), time(9, 5))
        self.assertEqual(time_text("09:05:00"), "09:05")


if __name__ == "__main__":
    unittest.main()

