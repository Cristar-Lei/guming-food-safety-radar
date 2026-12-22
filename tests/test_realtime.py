from __future__ import annotations

import unittest
from datetime import date, datetime
from unittest.mock import patch

from app import realtime
from app.rules import Finding, StoreRisk


def _risk(rule: str = "temperature_high", level: str = "high") -> StoreRisk:
    return StoreRisk(
        store_id=1,
        store_name="奶茶门店杭州西湖店",
        report_date=date(2026, 12, 6),
        score=60,
        level=level,
        findings=[Finding(rule, level, "标题", "详情", {})],
        suggestions=["检查冰箱"],
    )


class RealtimeTest(unittest.TestCase):
    def test_fingerprint_is_stable_and_changes_with_rule(self) -> None:
        first = realtime.alert_fingerprint(_risk())
        second = realtime.alert_fingerprint(_risk())
        changed = realtime.alert_fingerprint(_risk("expiry_high"))
        self.assertEqual(first, second)
        self.assertNotEqual(first, changed)

    def test_alert_key_contains_store_date_and_level(self) -> None:
        key = realtime.alert_key(_risk())
        self.assertIn("1:2026-12-06:high:", key)

    def test_alert_key_changes_for_each_scan_cycle(self) -> None:
        first = realtime.alert_key(_risk(), cycle_id="20261206T101500")
        second = realtime.alert_key(_risk(), cycle_id="20261206T102000")
        self.assertNotEqual(first, second)
        self.assertIn("20261206T101500", first)

    def test_min_level_filter(self) -> None:
        self.assertTrue(realtime.meets_min_level("severe", "high"))
        self.assertTrue(realtime.meets_min_level("high", "high"))
        self.assertFalse(realtime.meets_min_level("medium", "high"))
        self.assertFalse(realtime.meets_min_level("high", "severe"))

    def test_quiet_fingerprint_ignores_score_changes_for_same_rules(self) -> None:
        first = _risk()
        second = _risk()
        second.score = 90
        self.assertEqual(realtime.quiet_fingerprint(first), realtime.quiet_fingerprint(second))
        self.assertNotEqual(
            realtime.quiet_fingerprint(first),
            realtime.quiet_fingerprint(_risk("expiry_high")),
        )

    def test_quiet_snapshot_round_trip(self) -> None:
        risk = _risk()
        row = {
            "risk_json": realtime._risk_snapshot(risk),
            "alert_date": date(2026, 12, 6),
            "level": "high",
        }
        restored = realtime.risk_from_quiet_row(row)
        self.assertEqual(restored.store_id, risk.store_id)
        self.assertEqual(restored.store_name, risk.store_name)
        self.assertEqual(restored.report_date, risk.report_date)
        self.assertEqual(restored.level, risk.level)
        self.assertEqual(restored.findings[0].rule, "temperature_high")
        self.assertEqual(restored.suggestions, ["检查冰箱"])

    def test_realtime_alert_creates_open_alert_closure(self) -> None:
        with (
            patch("app.realtime.db.fetch_one", return_value=None),
            patch("app.realtime.db.execute") as execute,
        ):
            realtime._ensure_open_closure(
                object(),
                alert_id=101,
                key="1:2026-12-14:high:test",
                risk=_risk(),
                now=datetime(2026, 12, 14, 10, 0),
            )

        sql, params = execute.call_args.args[1:3]
        self.assertIn("INSERT INTO alert_closures", sql)
        self.assertIn("'open'", sql)
        self.assertEqual(params[1], 101)
        self.assertEqual(params[4], "cold_chain_temperature")
        self.assertEqual(
            params[-2],
            '{"realtime_level": "high", "score": 60, "findings": [{"rule": '
            '"temperature_high", "level": "high", "title": "标题"}]}',
        )


if __name__ == "__main__":
    unittest.main()
