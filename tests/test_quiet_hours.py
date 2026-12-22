from __future__ import annotations

import unittest
from datetime import datetime

from app import quiet_hours
from app.config import APP_TIMEZONE


class QuietHoursTest(unittest.TestCase):
    def test_same_day_window(self) -> None:
        window = quiet_hours.active_window(
            datetime(2026, 12, 6, 12, 30, tzinfo=APP_TIMEZONE),
            "12:00",
            "14:00",
        )
        self.assertIsNotNone(window)
        assert window is not None
        self.assertEqual(window.start, datetime(2026, 12, 6, 12, 0, tzinfo=APP_TIMEZONE))
        self.assertEqual(window.end, datetime(2026, 12, 6, 14, 0, tzinfo=APP_TIMEZONE))
        self.assertEqual(window.key, "20261206T1200")

    def test_cross_midnight_before_midnight(self) -> None:
        window = quiet_hours.active_window(
            datetime(2026, 12, 6, 23, 15, tzinfo=APP_TIMEZONE),
            "22:00",
            "08:00",
        )
        self.assertIsNotNone(window)
        assert window is not None
        self.assertEqual(window.start, datetime(2026, 12, 6, 22, 0, tzinfo=APP_TIMEZONE))
        self.assertEqual(window.end, datetime(2026, 12, 7, 8, 0, tzinfo=APP_TIMEZONE))

    def test_cross_midnight_after_midnight_uses_previous_start(self) -> None:
        window = quiet_hours.active_window(
            datetime(2026, 12, 7, 7, 30, tzinfo=APP_TIMEZONE),
            "22:00",
            "08:00",
        )
        self.assertIsNotNone(window)
        assert window is not None
        self.assertEqual(window.start, datetime(2026, 12, 6, 22, 0, tzinfo=APP_TIMEZONE))
        self.assertEqual(window.end, datetime(2026, 12, 7, 8, 0, tzinfo=APP_TIMEZONE))
        self.assertEqual(window.key, "20261206T2200")

    def test_inactive_and_invalid_windows(self) -> None:
        now = datetime(2026, 12, 6, 9, 0, tzinfo=APP_TIMEZONE)
        self.assertIsNone(quiet_hours.active_window(now, "22:00", "08:00"))
        self.assertIsNone(quiet_hours.active_window(now, "08:00", "08:00"))
        self.assertIsNone(quiet_hours.active_window(now, "bad", "08:00"))

    def test_end_boundary_is_outside_window(self) -> None:
        now = datetime(2026, 12, 7, 8, 0, tzinfo=APP_TIMEZONE)
        self.assertIsNone(quiet_hours.active_window(now, "22:00", "08:00"))


if __name__ == "__main__":
    unittest.main()
