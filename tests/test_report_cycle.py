from __future__ import annotations

import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.risk_agent import daily_report_date, realtime_report_date
from app.seed import _daily_store_plan, _realtime_store_plan


TZ = ZoneInfo("Asia/Shanghai")


class ReportCycleTest(unittest.TestCase):
    def test_daily_reviews_yesterday_while_realtime_uses_today(self) -> None:
        now = datetime(2026, 12, 6, 9, 0, tzinfo=TZ)
        self.assertEqual(daily_report_date(now), date(2026, 12, 5))
        self.assertEqual(realtime_report_date(now), date(2026, 12, 6))

    def test_daily_and_realtime_samples_use_different_stores(self) -> None:
        day = date(2026, 12, 6)
        daily_plan = _daily_store_plan(0, day)
        realtime_plan = _realtime_store_plan(1, day)

        self.assertIn("temp_window", daily_plan)
        self.assertNotIn("batch_expiry", daily_plan)
        self.assertIn("temp_window", realtime_plan)
        self.assertEqual(_daily_store_plan(1, day), {})
        self.assertEqual(_realtime_store_plan(0, day), {})


if __name__ == "__main__":
    unittest.main()
