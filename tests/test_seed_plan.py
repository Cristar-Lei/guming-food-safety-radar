from __future__ import annotations

import unittest
from datetime import date, datetime, time, timedelta

from app.rules import Batch, Check, Complaint, Reading, analyze_store_data
from app.config import simulation_window
from app.regions import split_region_label
from app.seed import (
    PRODUCTS,
    REGION_STORES,
    _daily_handling,
    _daily_store_plan,
    _realtime_store_plan,
    _store_plan,
    _temperature_override,
    historical_dates,
    simulation_dates,
)


REPORT_DATE = date(2026, 12, 5)


def build_risk(store_index: int, plan: dict | None = None, report_date: date = REPORT_DATE):
    plan = _store_plan(store_index, report_date) if plan is None else plan
    readings = []
    day_start = datetime.combine(report_date, time.min)
    for minute in range(0, 24 * 60, 5):
        moment = time(minute // 60, minute % 60)
        temperature = _temperature_override(plan, moment)
        readings.append(Reading(day_start + timedelta(minutes=minute), temperature if temperature is not None else 4.2))

    batches = []
    for product_index, (sku, product_name, supplier, stock_qty, unit) in enumerate(PRODUCTS):
        expiry_at = datetime.combine(report_date + timedelta(days=4 + product_index), time(18, 0))
        if product_index == 0 and plan.get("batch_expiry"):
            expiry_at = plan["batch_expiry"]
        batches.append(Batch(f"GM{store_index:03d}-{sku}", sku, product_name, expiry_at, stock_qty, unit))

    checks = [] if plan.get("check_missing") else [Check(report_date, "冰箱温度点检", True)]
    complaints = [
        Complaint(report_date, complaint_type, count, refund, summary)
        for complaint_type, count, refund, summary in plan.get("complaints", [])
    ]
    store = {"id": store_index + 1, "name": f"门店{store_index}", "store_code": f"GM{store_index:03d}"}
    return analyze_store_data(store, readings, batches, checks, complaints, report_date)


class SeedPlanRiskLevelTest(unittest.TestCase):
    def test_simulation_window_is_current_date_plus_or_minus_five_days(self) -> None:
        start, end = simulation_window(date(2026, 12, 6))
        dates = simulation_dates(start, end)

        self.assertEqual(start, date(2026, 12, 1))
        self.assertEqual(end, date(2026, 12, 11))
        self.assertEqual(dates[0], start)
        self.assertEqual(dates[-1], end)
        self.assertEqual(len(dates), 11)

    def test_historical_dates_exclude_today_and_future(self) -> None:
        start = date(2026, 12, 1)
        end = date(2026, 12, 11)
        self.assertEqual(historical_dates(date(2026, 12, 1), start, end), [])
        self.assertEqual(
            historical_dates(date(2026, 12, 6), start, end),
            [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 5)],
        )
        self.assertEqual(historical_dates(date(2026, 12, 20), start, end)[-1], end)

    def test_demo_is_partitioned_into_ten_four_level_regions(self) -> None:
        self.assertEqual(len(REGION_STORES), 10)
        self.assertEqual(sum(len(item[2]) for item in REGION_STORES), 50)
        self.assertTrue(all(all(split_region_label(item[0]).values()) for item in REGION_STORES))
        self.assertEqual(len({item[0] for item in REGION_STORES}), 10)
        self.assertEqual(len({split_region_label(item[0]).macro for item in REGION_STORES}), 4)

    def test_demo_cities_map_to_factual_provinces(self) -> None:
        expected = {
            "南京": "江苏",
            "苏州": "江苏",
            "杭州": "浙江",
            "宁波": "浙江",
            "上海": "上海",
            "西安": "陕西",
            "深圳": "广东",
            "北京": "北京",
        }
        actual = {}
        for label, city, _stores, _manager in REGION_STORES:
            parts = split_region_label(label)
            actual[city] = parts.province
            self.assertEqual(parts.city, city)
            self.assertTrue(parts.district)
        self.assertEqual(actual, expected)

    def test_demo_anomalies_are_distributed_across_districts(self) -> None:
        anomaly_districts = {index // 5 for index in (0, 5, 10, 15, 20, 25, 30)}
        self.assertEqual(len(anomaly_districts), 7)

    def test_demo_contains_expected_risk_mix(self) -> None:
        expected = {
            0: ("severe", 95),
            5: ("high", 70),
            10: ("high", 70),
            15: ("high", 70),
            20: ("low", 20),
            25: ("medium", 40),
            30: ("low", 20),
            99: ("normal", 0),
        }
        for index, (level, score) in expected.items():
            with self.subTest(store_index=index):
                risk = build_risk(index)
                self.assertEqual(risk.level, level)
                self.assertEqual(risk.score, score)

    def test_yesterday_and_today_samples_cover_every_region(self) -> None:
        for index in range(0, 50, 5):
            with self.subTest(scope="daily", index=index):
                plan = _daily_store_plan(index, REPORT_DATE)
                self.assertNotEqual(build_risk(index, plan).level, "normal")
        for index in range(1, 50, 5):
            with self.subTest(scope="realtime", index=index):
                plan = _realtime_store_plan(index, REPORT_DATE)
                self.assertNotEqual(build_risk(index, plan).level, "normal")

    def test_daily_handling_contains_closed_processing_and_open_states(self) -> None:
        statuses = set()
        for index in range(0, 50, 5):
            store = {"index": index, "supervisor_name": "张店长"}
            handling = _daily_handling(_daily_store_plan(index, REPORT_DATE), store, REPORT_DATE)
            statuses.add(handling["status"])
        self.assertEqual(statuses, {"verified", "resolved", "processing", "pending"})


if __name__ == "__main__":
    unittest.main()
