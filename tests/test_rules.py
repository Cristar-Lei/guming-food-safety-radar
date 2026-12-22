from __future__ import annotations

import unittest
from datetime import date, datetime, timedelta

from app.rules import (
    ADVICE_BY_LEVEL,
    Batch,
    Check,
    Complaint,
    Finding,
    Reading,
    analyze_store_data,
    classify_check,
    classify_complaints,
    classify_data_quality,
    classify_expiry,
    classify_temperature,
    max_continuous_window,
    score_findings,
)


REPORT_DATE = date(2026, 12, 5)


def dt(hour: int, minute: int, day: int = 5) -> datetime:
    return datetime(2026, 12, day, hour, minute)


def series(start_hour: int, start_minute: int, count: int, temperature: float, step_minutes: int = 5) -> list[Reading]:
    start = dt(start_hour, start_minute)
    return [Reading(start + timedelta(minutes=index * step_minutes), temperature) for index in range(count)]


class TemperatureRuleTest(unittest.TestCase):
    def test_high_temperature_requires_thirty_continuous_minutes(self) -> None:
        finding = classify_temperature(series(2, 10, 12, 9.8))
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "high")
        self.assertIn("55", finding.detail)

    def test_temperature_gap_breaks_continuous_window(self) -> None:
        readings = series(2, 10, 4, 9.0) + series(3, 0, 4, 9.0)
        window = max_continuous_window(readings, 8.0)
        self.assertLess(window.duration_minutes, 30)
        finding = classify_temperature(readings)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "medium")

    def test_ten_minute_sampling_jitter_keeps_continuous_window(self) -> None:
        start = dt(2, 10)
        readings = [
            Reading(start + timedelta(minutes=10 * index, seconds=index * 2), 9.0)
            for index in range(4)
        ]
        finding = classify_temperature(readings)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "high")

    def test_short_temperature_excursion_is_low(self) -> None:
        finding = classify_temperature(series(2, 10, 1, 9.0))
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "low")

    def test_medium_temperature_requires_two_hours_above_six(self) -> None:
        finding = classify_temperature(series(1, 0, 25, 6.8))
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "medium")
        self.assertIn("120", finding.detail)

    def test_normal_temperature_has_no_finding(self) -> None:
        self.assertIsNone(classify_temperature(series(0, 0, 288, 4.2)))

    def test_ten_minutes_above_twelve_is_high(self) -> None:
        finding = classify_temperature(series(2, 10, 3, 14.0))
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "high")

    def test_five_minute_excursion_above_eight_is_low(self) -> None:
        finding = classify_temperature(series(2, 10, 2, 8.5))
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "low")

    def test_single_reading_above_twelve_is_medium(self) -> None:
        finding = classify_temperature(series(2, 10, 1, 14.0))
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "medium")


class ExpiryRuleTest(unittest.TestCase):
    def test_expiry_under_24_hours_is_high(self) -> None:
        batch = Batch("MILK-1", "MILK", "鲜奶", dt(18, 0), 18, "箱")
        finding = classify_expiry([batch], REPORT_DATE)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "high")
        self.assertIn("9.0", finding.detail)

    def test_expiry_under_48_hours_is_low(self) -> None:
        batch = Batch("MILK-2", "MILK", "鲜奶", datetime(2026, 12, 7, 6, 0), 10, "箱")
        finding = classify_expiry([batch], REPORT_DATE)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "low")

    def test_expiry_under_24_hours_is_medium(self) -> None:
        batch = Batch("MILK-4", "MILK", "鲜奶", datetime(2026, 12, 6, 3, 0), 10, "箱")
        finding = classify_expiry([batch], REPORT_DATE)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "medium")

    def test_expired_stock_is_high(self) -> None:
        batch = Batch("MILK-3", "MILK", "鲜奶", datetime(2026, 12, 4, 12, 0), 10, "箱")
        finding = classify_expiry([batch], REPORT_DATE)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "high")
        self.assertIn("已过期", finding.detail)


class CheckAndComplaintRuleTest(unittest.TestCase):
    def test_missing_check_is_medium(self) -> None:
        finding = classify_check([], REPORT_DATE)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "medium")

    def test_incomplete_check_is_medium(self) -> None:
        finding = classify_check([Check(REPORT_DATE, "冰箱温度点检", False)], REPORT_DATE)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "medium")

    def test_food_safety_keyword_complaint_is_high(self) -> None:
        finding = classify_complaints([Complaint(REPORT_DATE, "发酸", 1, 18, "顾客反馈有酸味")], REPORT_DATE)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "high")

    def test_normal_service_complaint_is_not_food_safety(self) -> None:
        self.assertIsNone(classify_complaints([Complaint(REPORT_DATE, "服务慢", 1, 0, "等待较久")], REPORT_DATE))

    def test_repeated_service_complaints_are_low(self) -> None:
        finding = classify_complaints([Complaint(REPORT_DATE, "服务慢", 3, 15, "等待较久")], REPORT_DATE)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "low")

    def test_severe_symptom_complaint_marks_evidence(self) -> None:
        finding = classify_complaints(
            [Complaint(REPORT_DATE, "腹泻", 1, 68, "顾客饮用后腹泻")],
            REPORT_DATE,
        )
        self.assertIsNotNone(finding)
        self.assertEqual(finding.rule, "complaint_high")
        self.assertTrue(finding.evidence["severe_symptom"])


class DataQualityRuleTest(unittest.TestCase):
    def test_no_readings_is_medium(self) -> None:
        finding = classify_data_quality([])
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "medium")

    def test_high_offline_ratio_is_medium(self) -> None:
        readings = [Reading(dt(0, index * 5), 4.2, "offline" if index < 7 else "online") for index in range(10)]
        finding = classify_data_quality(readings)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "medium")

    def test_low_offline_ratio_is_low(self) -> None:
        readings = [Reading(dt(0, index * 5), 4.2, "offline" if index < 2 else "online") for index in range(10)]
        finding = classify_data_quality(readings)
        self.assertIsNotNone(finding)
        self.assertEqual(finding.level, "low")

    def test_all_online_has_no_finding(self) -> None:
        self.assertIsNone(classify_data_quality(series(0, 0, 24, 4.2)))


class ScoreTest(unittest.TestCase):
    def test_empty_findings_are_normal(self) -> None:
        self.assertEqual(score_findings([]), (0, "normal"))

    def test_single_high_dimension_is_high(self) -> None:
        finding = Finding("temperature_high", "high", "高温", "高温", {})
        self.assertEqual(score_findings([finding]), (70, "high"))

    def test_single_medium_dimension_is_medium(self) -> None:
        finding = Finding("expiry_medium", "medium", "临期", "临期", {})
        self.assertEqual(score_findings([finding]), (40, "medium"))

    def test_single_low_dimension_is_low(self) -> None:
        finding = Finding("temperature_low", "low", "短时偏高", "短时偏高", {})
        self.assertEqual(score_findings([finding]), (20, "low"))

    def test_two_dimensions_add_corroboration(self) -> None:
        findings = [
            Finding("temperature_high", "high", "高温", "高温", {}),
            Finding("expiry_medium", "medium", "临期", "临期", {}),
        ]
        self.assertEqual(score_findings(findings), (75, "high"))

    def test_cross_signal_forces_severe(self) -> None:
        finding = Finding("cross_signal", "severe", "交叉信号", "交叉信号", {})
        score, level = score_findings([finding])
        self.assertGreaterEqual(score, 95)
        self.assertEqual(level, "severe")


class AdviceStrengthTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = {
            "id": 1,
            "name": "奶茶门店杭州西湖店",
            "store_code": "GM001",
            "region": "杭州拱墅区",
        }

    def test_high_risk_advice_is_actionable_within_two_hours(self) -> None:
        risk = analyze_store_data(
            self.store,
            series(2, 10, 12, 9.8),
            [],
            [Check(REPORT_DATE, "冰箱温度点检", True)],
            [],
            REPORT_DATE,
        )
        self.assertEqual(risk.level, "high")
        self.assertEqual(risk.suggestions[0], ADVICE_BY_LEVEL["high"])
        self.assertIn("2 小时", risk.suggestions[0])

    def test_medium_risk_advice_is_same_day(self) -> None:
        risk = analyze_store_data(
            self.store,
            series(1, 0, 25, 6.8),
            [],
            [Check(REPORT_DATE, "冰箱温度点检", True)],
            [],
            REPORT_DATE,
        )
        self.assertEqual(risk.level, "medium")
        self.assertEqual(risk.suggestions[0], ADVICE_BY_LEVEL["medium"])
        self.assertIn("今日", risk.suggestions[0])

    def test_low_risk_advice_is_observation_not_emergency(self) -> None:
        risk = analyze_store_data(
            self.store,
            series(2, 10, 2, 8.5),
            [],
            [Check(REPORT_DATE, "冰箱温度点检", True)],
            [],
            REPORT_DATE,
        )
        self.assertEqual(risk.level, "low")
        self.assertEqual(risk.suggestions[0], ADVICE_BY_LEVEL["low"])
        self.assertIn("24 小时", risk.suggestions[0])
        self.assertNotIn("立即停用", risk.suggestions[0])

    def test_severe_risk_advice_requires_immediate_escalation(self) -> None:
        risk = analyze_store_data(
            self.store,
            series(2, 10, 12, 9.8),
            [Batch("MILK-1", "MILK", "鲜奶", dt(18, 0), 18, "箱")],
            [Check(REPORT_DATE, "冰箱温度点检", True)],
            [Complaint(REPORT_DATE, "发酸", 1, 18, "顾客反馈有酸味")],
            REPORT_DATE,
        )
        self.assertEqual(risk.level, "severe")
        self.assertEqual(risk.suggestions[0], ADVICE_BY_LEVEL["severe"])
        self.assertIn("立即停用", risk.suggestions[0])
        self.assertIn("上报", risk.suggestions[0])


class StoreRiskTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = {
            "id": 1,
            "name": "奶茶门店杭州西湖店",
            "store_code": "GM001",
            "region": "杭州拱墅区",
            "manager_name": "王敏",
            "supervisor_name": "张店长",
        }

    def test_cross_signal_is_severe_and_capped_at_100(self) -> None:
        risk = analyze_store_data(
            self.store,
            series(2, 10, 12, 9.8),
            [Batch("MILK-1", "MILK", "鲜奶", dt(18, 0), 18, "箱")],
            [Check(REPORT_DATE, "冰箱温度点检", True)],
            [Complaint(REPORT_DATE, "发酸", 1, 18, "顾客反馈有酸味")],
            REPORT_DATE,
        )
        self.assertEqual(risk.level, "severe")
        self.assertGreaterEqual(risk.score, 95)
        self.assertLessEqual(risk.score, 100)
        self.assertIn("cross_signal", {finding.rule for finding in risk.findings})

    def test_high_plus_medium_is_scored_above_single_high(self) -> None:
        risk = analyze_store_data(
            self.store,
            series(2, 10, 12, 9.8),
            [],
            [],
            [],
            REPORT_DATE,
        )
        self.assertEqual(risk.level, "high")
        self.assertEqual(risk.score, 75)

    def test_normal_store_is_normal(self) -> None:
        risk = analyze_store_data(
            self.store,
            series(0, 0, 288, 4.2),
            [Batch("MILK-9", "MILK", "鲜奶", datetime(2026, 12, 9, 18, 0), 10, "箱")],
            [Check(REPORT_DATE, "冰箱温度点检", True)],
            [],
            REPORT_DATE,
        )
        self.assertEqual(risk.level, "normal")
        self.assertEqual(risk.score, 0)
        self.assertEqual(risk.findings, [])


if __name__ == "__main__":
    unittest.main()
